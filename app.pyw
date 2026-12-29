import tkinter as tk, threading, json, asyncio
from http.server import BaseHTTPRequestHandler,HTTPServer
state={"title":"Ничего не играет","artist":"","playing":False,"size":28,"bg":"#14161A","fg":"#F2E8D5","accent":"#D98E4A","radius":16,"opacity":0.92,"cover":"","visible":8,"fade":1}
async def poll():
    try:
        from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Mgr
        mgr=await Mgr.request_async()
        while True:
            s=mgr.get_current_session()
            if s:
                p=await s.try_get_media_properties_async(); info=s.get_playback_info()
                cover=""
                try:
                    from winsdk.windows.storage.streams import Buffer,InputStreamOptions
                    stream=await p.thumbnail.open_read_async(); buf=Buffer(stream.size); await stream.read_async(buf,stream.size,InputStreamOptions.READ_AHEAD)
                    import base64; cover="data:image/jpeg;base64,"+base64.b64encode(bytes(buf)).decode()
                except: pass
                state.update(title=p.title or "Без названия",artist=p.artist or "",playing=str(info.playback_status)=="Playing",cover=cover)
            await asyncio.sleep(1)
    except Exception as e: state['title']="Ошибка медиа: "+str(e)
threading.Thread(target=lambda:asyncio.run(poll()),daemon=True).start()
HTML="""<!doctype html><meta charset=utf-8><style>body{margin:0;background:transparent;font-family:Segoe UI}.card{display:inline-flex;gap:14px;align-items:center;padding:14px 20px}.dot{width:14px;height:14px;border-radius:50%}.t{font-weight:700}.a{opacity:.75;font-size:.65em}</style><div class=card id=c><img id=cover style="width:64px;height:64px;border-radius:10px;object-fit:cover"><div class=dot id=d></div><div><div class=t id=t></div><div class=a id=a></div></div></div><script>async function u(){let s=await(await fetch('/state')).json();c.style.background=s.bg;c.style.color=s.fg;c.style.borderRadius=s.radius+'px';c.style.opacity=s.opacity;c.style.fontSize=s.size+'px';d.style.background=s.accent;t.textContent=(s.playing?'▶ ':'⏸ ')+s.title;a.textContent=s.artist;cover.src=s.cover;cover.style.display=s.cover?'block':'none'}let last='',timer;async function u2(){await u();let key=t.textContent+a.textContent;if(key!==last){last=key;c.style.transition='opacity .3s';c.style.opacity=window._op||1;clearTimeout(timer);let s=await(await fetch('/state')).json();window._op=s.opacity;if(s.visible>0)timer=setTimeout(()=>{c.style.transition='opacity '+s.fade+'s';c.style.opacity=0},s.visible*1000)}}setInterval(u2,1000);u2()</script>"""
class H(BaseHTTPRequestHandler):
    def do_GET(s):
        if s.path=='/state': body=json.dumps(state).encode(); ct='application/json'
        else: body=HTML.encode(); ct='text/html; charset=utf-8'
        s.send_response(200); s.send_header('Content-Type',ct); s.end_headers(); s.wfile.write(body)
    def log_message(s,*a): pass
threading.Thread(target=lambda:HTTPServer(('127.0.0.1',8766),H).serve_forever(),daemon=True).start()
root=tk.Tk(); root.title("AleievPlay Now Playing"); root.geometry("440x520"); root.configure(bg="#14161A")
tk.Label(root,text="СЕЙЧАС ИГРАЕТ",bg="#14161A",fg="#F2E8D5",font=("Segoe UI",16,"bold")).pack(pady=10)
tk.Label(root,text="Источник в Streamlabs/OBS:\nhttp://127.0.0.1:8766/",bg="#14161A",fg="#D98E4A").pack()
now=tk.Label(root,text="",bg="#14161A",fg="#F2E8D5",wraplength=400); now.pack(pady=6)
preview=tk.Label(root,text="Предпросмотр плашки",bg=state['bg'],fg=state['fg'],font=("Segoe UI",14,"bold"),padx=18,pady=14); preview.pack(pady=8)
def copy_url():
    root.clipboard_clear(); root.clipboard_append("http://127.0.0.1:8766/"); now.config(text="Ссылка скопирована")
tk.Button(root,text="Копировать ссылку для Streamlabs",bg="#D98E4A",font=("Segoe UI",11,"bold"),command=copy_url).pack(pady=6)
def slider(label,key,frm,to):
    tk.Label(root,text=label,bg="#14161A",fg="#F2E8D5").pack()
    sc=tk.Scale(root,from_=frm,to=to,resolution=0.01 if key in ("opacity","fade") else 1,orient="horizontal",length=340,bg="#14161A",fg="#F2E8D5",highlightthickness=0,command=lambda v:state.update({key:float(v) if key=='opacity' else int(float(v))})); sc.set(state[key]); sc.pack()
slider("Размер текста","size",16,48); slider("Скругление","radius",0,40); slider("Прозрачность","opacity",0.3,1); slider("Видимо секунд (0 всегда)","visible",0,30); slider("Затухание секунд","fade",0,5)
for name,key in [("Тёмная","bg"),("Кремовая","fg"),("Янтарь","accent")]:
    tk.Label(root,text=name+" "+state[key],bg="#14161A",fg="#F2E8D5").pack()
def tick():
    now.config(text=state['title']+' — '+state['artist']); preview.config(text=('▶ ' if state['playing'] else '⏸ ')+state['title']+'\n'+state['artist'],font=('Segoe UI',max(10,int(state['size']*0.6)),'bold')); root.after(500,tick)
tick(); root.mainloop()
