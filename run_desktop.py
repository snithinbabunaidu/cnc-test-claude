"""Portable Windows launcher. PyInstaller bundles Python and all UI assets."""
import argparse
import json
import logging
import os
import socket
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path


def self_test(report_path):
    from swissnc.paths import ROOT, DATA
    from swissnc.pipeline import JobInputs, run_job
    from swissnc.api.review import approve, approval_valid
    from swissnc.api.app import app
    from swissnc.llm.local import pdf_images
    import pypdfium2
    from PIL import Image
    import tkinter as tk
    probe = tk.Tk()
    probe.withdraw()
    probe.update()
    probe.destroy()
    result = run_job(JobInputs(DATA / 'self-test', [ROOT / 'examples' / 'simple_step_manifest.json'],
                               options={'provider': 'manual'}), lambda _: None, lambda _: {})
    assert result.release.value == 'PASS', result.summary
    assert result.verification.simulation['moves']
    saved = result.model_dump(mode='json')
    saved['approval'] = approve(saved, 'Build self-test', result.verification.nc_sha256,
                                ['drawing', 'simulation', 'setup', 'evaluation_only'])
    assert approval_valid(saved)
    saved['nc_text'] += '(changed)'
    assert not approval_valid(saved)
    assert (ROOT / 'frontend' / 'studio.js').exists()
    report = {'passed': True, 'version': '0.2.0', 'frozen': bool(getattr(sys, 'frozen', False)),
              'moves': len(result.verification.simulation['moves']), 'release': result.release.value,
              'nc_sha256': result.verification.nc_sha256, 'data_dir': str(DATA),
              'checks': ['bundled imports', 'asset paths', 'offline planning', 'postprocessor', 'verification', 'playback', 'approval integrity'],
              'not_tested': ['live local-model inference', 'physical machine', 'Windows code signing']}
    Path(report_path).write_text(json.dumps(report, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--report', default='swissnc-self-test.json')
    parser.add_argument('--data-dir')
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    if args.data_dir:
        os.environ['SWISSNC_DATA_DIR'] = str(Path(args.data_dir).resolve())
    from swissnc.paths import DATA
    DATA.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=DATA / 'application.log', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    if args.self_test:
        self_test(args.report)
        return
    import uvicorn
    from swissnc.api.app import app
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(('127.0.0.1', args.port))
    port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_config=None,
                                          access_log=False, loop='asyncio', http='h11'))
    if args.headless:
        server.run(sockets=[sock])
        return
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk()
    root.title('SwissNC Studio · Evaluation')
    root.geometry('530x280')
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=24)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='SwissNC Studio', font=('Segoe UI', 22, 'bold')).pack(anchor='w')
    ttk.Label(frame, text='Local programming & simulation · Windows evaluation 0.2', wraplength=470).pack(anchor='w', pady=(4, 18))
    status = ttk.Label(frame, text='Starting the local application…')
    status.pack(anchor='w')
    ttk.Label(frame, text='Keep this window open while using SwissNC.\nYour work is saved on this PC. Closing stops running jobs.', wraplength=470).pack(anchor='w', pady=12)
    buttons = ttk.Frame(frame)
    buttons.pack(anchor='w')
    open_button = ttk.Button(buttons, text='Open application', command=lambda: webbrowser.open(url), state='disabled')
    open_button.pack(side='left', padx=(0, 8))

    def close():
        active = any(j['status'] in ('running', 'queued', 'waiting_for_answers') for j in app.state.store.list())
        if active and not messagebox.askyesno('Job running', 'Closing will stop the current job. Close SwissNC?'):
            return
        server.should_exit = True
        root.destroy()
    ttk.Button(buttons, text='Exit', command=close).pack(side='left')
    root.protocol('WM_DELETE_WINDOW', close)
    thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    thread.start()

    def ready():
        if server.started:
            status.config(text='Running privately at ' + url)
            open_button.config(state='normal')
            webbrowser.open(url)
        elif thread.is_alive():
            root.after(150, ready)
        else:
            status.config(text='Could not start. See application.log in ' + str(DATA))
    root.after(150, ready)
    root.mainloop()
    thread.join(timeout=3)
    sock.close()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        detail = traceback.format_exc()
        logging.error(detail)
        if '--self-test' in sys.argv or '--headless' in sys.argv:
            if sys.stderr:
                sys.stderr.write(detail)
        else:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, detail[-2500:], 'SwissNC could not start', 16)
        sys.exit(1)
