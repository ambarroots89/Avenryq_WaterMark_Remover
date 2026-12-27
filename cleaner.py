"""Local video cleaner: offline FFmpeg export, original frame timing."""
import io
from PIL import Image, ImageTk
import math
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0

def executable():
    local = Path(__file__).with_name('ffmpeg.exe')
    if local.exists():
        return str(local)
    found = shutil.which('ffmpeg')
    if found:
        return found
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()

TEST_SECONDS = 3

def input_options(source, start, low):
    options = ['-threads', '2'] if low else []
    if start is not None:
        options += ['-ss', str(start)]
    return options + ['-i', str(source)]


def patch_command(ffmpeg, source, area, low, start):
    x, y, w, h = area
    limit = ['-t', str(TEST_SECONDS)] if start is not None else []
    return [ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin',
            *input_options(source, start, low), '-map', '0:v:0', *limit,
            '-filter_threads', '1', '-vf', f'format=yuv444p,crop={w}:{h}:{x}:{y}:exact=1',
            '-c:v', 'rawvideo', '-threads', '1', '-enc_time_base', 'demux',
            '-fps_mode', 'passthrough', '-avoid_negative_ts', 'disabled', '-f', 'nut', 'pipe:1']


def command(ffmpeg, source, target, patch, area, crf, low, start=None, offset=0):
    x, y = area[:2]
    limit = ['-t', str(TEST_SECONDS)] if start is not None else []
    graph = (f'[0:v:0]format=yuv444p[base];[base][1:v:0]'
             f'overlay={x}:{y}:format=yuv444:eof_action=pass:repeatlast=0,format=yuv420p[out]')
    return [ffmpeg, '-hide_banner', '-nostdin', '-y', *input_options(source, start, low),
            '-itsoffset', f'{offset:.6f}', '-threads', '1', '-i', str(patch), *limit,
            '-filter_complex_threads', '1', '-filter_complex', graph,
            '-map', '[out]', '-map', '0:a:0?', '-c:v', 'libx264', '-preset', 'medium',
            '-crf', str(crf), '-threads', '2' if low else '0', '-fps_mode', 'passthrough',
            '-enc_time_base:v', 'filter', '-c:a', 'aac', '-b:a', '256k',
            '-movflags', '+faststart', '-progress', 'pipe:1', '-nostats', str(target)]


def calibration_command(ffmpeg, source, area, low):
    args = patch_command(ffmpeg, source, area, low, 0)
    vf = args.index('-vf') + 1
    args[vf] = "select=isnan(prev_selected_t)+gte(t-prev_selected_t\\,0.25)," + args[vf]
    return args


class App:
    def __init__(self, root):
        self.root = root
        self.ffmpeg = executable()
        self.events = queue.Queue()
        self.busy = False
        self.proc = None
        self.cancelled = threading.Event()
        self.source = None
        self.rect = None
        self.anchor = None
        self.size = None
        root.title('Video Cleaner — smooth MP4 export')
        width = min(1000, root.winfo_screenwidth() - 50)
        height = min(650, root.winfo_screenheight() - 115)
        root.geometry(f'{width}x{height}+30+25')
        root.minsize(500, 400)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.worker = None
        self.closing = False
        self.image = None
        self.output = None
        outer = ttk.Frame(root, padding=8)
        outer.pack(fill='both', expand=True)
        bar = ttk.Frame(outer); bar.pack(fill='x')
        self.openbtn = ttk.Button(bar, text='Choose Video', command=self.open); self.openbtn.pack(side='left')
        self.filename = ttk.Label(bar, text='No video selected'); self.filename.pack(side='left', padx=8)
        framebar = ttk.Frame(outer); framebar.pack(fill='x', pady=4)
        ttk.Label(framebar, text='Preview at second:').pack(side='left')
        self.second = tk.StringVar(value='0')
        self.entry = ttk.Entry(framebar, width=6, textvariable=self.second); self.entry.pack(side='left', padx=4)
        self.previewbtn = ttk.Button(framebar, text='Refresh preview', command=self.preview); self.previewbtn.pack(side='left')
        ttk.Label(outer, text='Only changes the preview frame. Removal applies to the whole video.').pack(anchor='w')
        controls = ttk.Frame(outer); controls.pack(fill='x', pady=5)
        self.quality = tk.StringVar(value='High quality')
        self.qualitybox = ttk.Combobox(controls, state='readonly', textvariable=self.quality, values=['High quality', 'Maximum quality (larger file)'], width=27); self.qualitybox.pack(side='left')
        self.exportbtn = ttk.Button(controls, text='Export MP4', command=self.export); self.exportbtn.pack(side='left', padx=5)
        self.cancelbtn = ttk.Button(controls, text='Cancel', command=self.cancel, state='disabled'); self.cancelbtn.pack(side='left')
        self.low = tk.BooleanVar(value=True)
        ttk.Checkbutton(controls, text='Low Resource mode', variable=self.low).pack(side='left', padx=8)
        testbar = ttk.Frame(outer)
        testbar.pack(fill='x')
        self.testbtn = ttk.Button(testbar, text='Export 3-second test', command=lambda: self.export(test=True))
        self.testbtn.pack(side='left')
        ttk.Label(testbar, text='Starts at the preview time.').pack(side='left', padx=6)
        self.classic = tk.BooleanVar(value=False)
        self.classicbtn = ttk.Checkbutton(testbar, text='Use older box fill', variable=self.classic)
        self.classicbtn.pack(side='left', padx=8)
        ttk.Label(outer, text='Maximum quality creates larger files. Re-encoding is not lossless.').pack(anchor='w')
        self.status = tk.StringVar(value='Choose a video and drag a box around the watermark.')
        ttk.Label(outer, textvariable=self.status, wraplength=850).pack(anchor='w')
        self.folderbtn = ttk.Button(outer, text='Open Output Folder', command=self.openfolder, state='disabled'); self.folderbtn.pack(anchor='w', pady=3)
        self.canvas = tk.Canvas(outer, bg='#161c28', highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', self.redraw)
        self.canvas.bind('<Button-1>', self.down)
        self.canvas.bind('<B1-Motion>', self.drag)
        self.canvas.bind('<ButtonRelease-1>', self.up)
        root.after(100, self.poll)

    def setbusy(self, value):
        self.busy = value
        for b in (self.openbtn, self.previewbtn, self.exportbtn, self.testbtn, self.entry, self.classicbtn):
            b.configure(state='disabled' if value else 'normal')
        self.qualitybox.configure(state='disabled' if value else 'readonly')

    def open(self):
        p = filedialog.askopenfilename(filetypes=[('Video', '*.mp4 *.mov *.webm *.mkv *.m4v'), ('All files', '*.*')])
        if p:
            self.source = Path(p); self.rect = None; self.size = None
            self.image = None; self.canvas.delete('all')
            self.filename.configure(text=self.source.name)
            self.second.set('0'); self.preview()

    def preview(self):
        if self.busy or not self.source: return
        try:
            second = float(self.second.get())
            if not math.isfinite(second) or second < 0: raise ValueError()
        except ValueError:
            messagebox.showerror('Preview', 'Enter a nonnegative number of seconds.'); return
        self.cancelled.clear()
        self.setbusy(True)
        self.status.set('Loading preview...')
        source = self.source
        def work():
            try:
                self.proc = subprocess.Popen([self.ffmpeg, '-hide_banner', '-nostdin', '-ss', str(second), '-i', str(source),
                                    '-map', '0:v:0', '-frames:v', '1', '-f', 'image2pipe', '-c:v', 'png', '-threads', '1', 'pipe:1'],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=FLAGS)
                if self.cancelled.is_set(): self.proc.terminate()
                out, error = self.proc.communicate(timeout=60)
                result = self.proc.returncode
                self.proc = None
                if self.cancelled.is_set(): return
                info = error.decode(errors='replace')
                if any(s in info for s in ('smpte2084', 'arib-std-b67', 'bt2020')):
                    raise ValueError('HDR/wide-gamut input is not supported by this version; export an SDR original first.')
                if result or not out.startswith(b'\x89PNG'):
                    raise ValueError('No preview frame at this time. Try second 0.\n'+info[-1200:])
                self.events.put(('preview', out))
            except Exception as e:
                if self.proc and self.proc.poll() is None: self.proc.kill(); self.proc.wait()
                self.proc = None
                self.events.put(('error', str(e)))
        self.worker = threading.Thread(target=work, daemon=True); self.worker.start()

    def redraw(self, event=None):
        if not self.image: return
        cw, ch = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        ratio = min(cw / self.size[0], ch / self.size[1])
        width, height = max(1, round(self.size[0]*ratio)), max(1, round(self.size[1]*ratio))
        self.sx, self.sy = width/self.size[0], height/self.size[1]
        self.ox, self.oy = (cw-width)//2, (ch-height)//2
        self.photo = ImageTk.PhotoImage(self.image.resize((width,height), Image.Resampling.LANCZOS))
        self.canvas.delete('all'); self.canvas.create_image(self.ox,self.oy,anchor='nw',image=self.photo)
        self.drawbox()

    def openfolder(self):
        if self.output: os.startfile(str(Path(self.output).parent))

    def drawbox(self):
        self.canvas.delete('box')
        if self.rect:
            x,y,w,h = self.rect
            self.canvas.create_rectangle(self.ox+x*self.sx,self.oy+y*self.sy,self.ox+(x+w)*self.sx,self.oy+(y+h)*self.sy, outline='#ffcf33', width=2, tags='box')

    def point(self, e):
        return (max(0,min(self.size[0],round((e.x-self.ox)/self.sx))), max(0,min(self.size[1],round((e.y-self.oy)/self.sy))))
    def down(self,e):
        if self.busy or not self.size: return
        self.anchor = self.point(e); self.rect = None; self.drawbox()
    def drag(self,e):
        if self.busy or self.anchor is None: return
        x,y = self.point(e); ax,ay = self.anchor
        self.rect = (min(x,ax), min(y,ay), abs(x-ax), abs(y-ay)); self.drawbox()
    def up(self,e):
        if self.anchor is None: return
        self.drag(e); self.anchor = None
        self.status.set('Box selected. Export to create a new MP4.')

    def export(self, test=False):
        if self.busy: return
        if not self.source or not self.rect:
            messagebox.showinfo('Select an area', 'Choose a video and draw a box first.'); return
        try:
            from repair import learn_sparkle, patch_start, region, write_patch
            area = region(self.rect, self.size)
            if any(dimension % 2 for dimension in self.size):
                raise ValueError('MP4 export requires even video dimensions.')
            start = float(self.second.get()) if test else None
            if start is not None and (not math.isfinite(start) or start < 0):
                raise ValueError('Enter a preview time of zero seconds or later.')
        except (ValueError, ImportError) as exc:
            messagebox.showerror('Cannot start export', str(exc), parent=self.root)
            return
        suffix = '-test.mp4' if test else '-cleaned.mp4'
        name = filedialog.asksaveasfilename(
            parent=self.root, defaultextension='.mp4', initialfile=self.source.stem+suffix,
            filetypes=[('MP4 video', '*.mp4')])
        if not name:
            return
        target = Path(name)
        if target.exists():
            messagebox.showerror('Save', 'Choose a new filename to keep existing files.', parent=self.root)
            return
        source, rect = self.source, self.rect
        low = self.low.get()
        classic = self.classic.get()
        crf = 10 if self.quality.get().startswith('Maximum') else 16
        self.setbusy(True)
        self.cancelled.clear()
        self.cancelbtn.configure(state='normal')
        self.status.set('Step 1 of 2: analyzing motion and repairing the selected area...')
        def work():
            event = ('cancelled', None)
            try:
                with tempfile.TemporaryDirectory(prefix='.watermark-', dir=target.parent) as folder:
                    patch = Path(folder) / 'patch.nut'
                    temp = Path(folder) / 'output.mp4'
                    with tempfile.TemporaryFile(mode='w+b') as err:
                        def run(args, consume, stage):
                            err.seek(0)
                            err.truncate()
                            with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=err, creationflags=FLAGS) as proc:
                                self.proc = proc
                                try:
                                    if self.cancelled.is_set():
                                        return
                                    consume(proc.stdout)
                                    if self.cancelled.is_set():
                                        return
                                    if proc.wait():
                                        err.seek(0)
                                        raise RuntimeError(stage + ': ' + err.read().decode(errors='replace')[-1600:])
                                finally:
                                    if proc.poll() is None:
                                        proc.kill()
                                        proc.wait()
                                    self.proc = None

                        def patch_progress(seconds):
                            method = 'Sparkle correction' if profile is not None else 'Background repair'
                            self.events.put(('progress', f'Step 1 of 2: {method}, {seconds:.1f} seconds'))

                        profile = None
                        if not classic and area[2] * area[3] <= 512**2:
                            def calibrate(stream):
                                nonlocal profile
                                profile = learn_sparkle(stream, rect, area, self.cancelled)
                            run(calibration_command(self.ffmpeg, source, area, low), calibrate,
                                'Could not inspect the watermark')
                        if self.cancelled.is_set():
                            return
                        run(patch_command(self.ffmpeg, source, area, low, start),
                            lambda stream: write_patch(stream, patch, rect, area, self.cancelled, patch_progress, profile),
                            'Could not prepare the repair')
                        if self.cancelled.is_set():
                            return
                        self.events.put(('progress', 'Step 2 of 2: encoding the MP4...'))

                        def progress(stream):
                            for line in stream:
                                if line.startswith(b'out_time='):
                                    timestamp = line.decode().strip().partition('=')[2]
                                    self.events.put(('progress', 'Step 2 of 2: encoded ' + timestamp))

                        run(command(self.ffmpeg, source, temp, patch, area, crf, low, start, patch_start(patch)),
                            progress, 'Could not encode the MP4')
                    if not self.cancelled.is_set():
                        if target.exists():
                            raise FileExistsError('Output already exists. Choose a new filename.')
                        os.rename(temp, target)
                        event = ('done', str(target))
            except Exception as exc:
                if not self.cancelled.is_set():
                    event = ('error', str(exc))
            finally:
                self.events.put(event)
        self.worker = threading.Thread(target=work, daemon=True); self.worker.start()

    def cancel(self):
        self.cancelled.set()
        if self.proc and self.proc.poll() is None: self.proc.terminate()
        self.status.set('Cancelling…')

    def poll(self):
        if self.closing:
            return
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'progress': self.status.set(value); continue
                self.setbusy(False); self.cancelbtn.configure(state='disabled')
                if kind == 'preview':
                    self.image = Image.open(io.BytesIO(value)).convert('RGB')
                    self.size = self.image.size
                    self.redraw(); self.status.set(f'{self.size[0]} x {self.size[1]} - draw a tight box around the watermark.')
                elif kind == 'done':
                    self.output = value; self.folderbtn.configure(state='normal'); self.status.set('Saved: '+value); messagebox.showinfo('Export complete', 'Saved to:\n'+value, parent=self.root)
                elif kind == 'cancelled': self.status.set('Cancelled. No new video was saved.')
                elif kind == 'error':
                    self.status.set('Could not complete. See the error message.'); messagebox.showerror('Video Cleaner', value)
        except queue.Empty: pass
        self.root.after(100,self.poll)

    def close(self):
        self.closing = True
        self.cancel()
        self.root.withdraw()
        self.waitclose()

    def waitclose(self):
        if self.worker and self.worker.is_alive(): self.root.after(100,self.waitclose)
        else: self.root.destroy()

if __name__ == '__main__':
    root = tk.Tk()
    try: App(root)
    except Exception as e:
        messagebox.showerror('Setup required', 'Run Start-Windows.bat first.\n\n'+str(e)); root.destroy()
    else: root.mainloop()
