#!/usr/bin/env python3
"""Local-only live Chromium DevTools mirror for an existing NeuralHub WebView2 page.

Uses the *real publisher WebView2 renderer* through CDP screenshots and input.
Useful when Wine's DirectComposition presentation remains completely white.
Does not execute manager, import weights, modify a Steam game, or prove NR frames.
Python stdlib only. Both listeners are loopback-only; no external connections.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import socket
import struct
import threading
from urllib.parse import urlsplit
from urllib.request import urlopen
import webbrowser

MAX_FRAME = 12 * 1024 * 1024
MAX_MESSAGE = 20 * 1024 * 1024

HTML = """<!doctype html><html lang="en"><meta charset="utf-8">
<title>NeuralHub 0.9 — actual WebView2 page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{margin:0;background:#17191e;color:#edf0f7;font:14px system-ui}
header{padding:10px 14px;display:flex;gap:14px;align-items:center}
#state{color:#f6cb83}#view{display:block;max-width:100%;margin:auto;cursor:default;
border:1px solid #444;outline:none}#error{white-space:pre-wrap;padding:12px}
</style><header><strong>NeuralHub 0.9 — live publisher WebView2</strong>
<span id="state">Connecting...</span><span>Click inside to type · Esc to leave</span></header>
<img id="view" tabindex="0" alt="Loading live NeuralHub page">
<div id="error"></div><script>
"use strict";
const view=document.getElementById("view"),status=document.getElementById("state");
const error=document.getElementById("error");
let width=1,height=1,inflight=false,pressed=false,lastMove=0;
function coords(e){
 const r=view.getBoundingClientRect();
 return {x:Math.max(0,Math.min(width,(e.clientX-r.left)*width/r.width)),
         y:Math.max(0,Math.min(height,(e.clientY-r.top)*height/r.height))};
}
function send(data){
 fetch("event",{method:"POST",headers:{"Content-Type":"application/json"},
 body:JSON.stringify(data)}).catch(e=>{status.textContent=String(e);});
}
async function refresh(){
 if(inflight)return;inflight=true;
 try{
  const r=await fetch("frame",{cache:"no-store"});
  if(!r.ok)throw Error((await r.text()).slice(0,400));
  width=Number(r.headers.get("X-View-Width"))||width;
  height=Number(r.headers.get("X-View-Height"))||height;
  const blob=await r.blob(),url=URL.createObjectURL(blob);
  const old=view.dataset.url;view.src=url;view.dataset.url=url;
  if(old)URL.revokeObjectURL(old);
  status.textContent="Live renderer ("+width+"×"+height+")";
  error.textContent="";
 }catch(e){status.textContent="CDP unavailable";error.textContent=String(e);}
 finally{inflight=false;}
}
setInterval(refresh,350);refresh();
view.addEventListener("mousedown",e=>{view.focus();pressed=true;
 send({type:"mousePressed",...coords(e),button:"left",clickCount:e.detail||1});e.preventDefault();});
view.addEventListener("mouseup",e=>{pressed=false;
 send({type:"mouseReleased",...coords(e),button:"left",clickCount:1});});
view.addEventListener("mousemove",e=>{if(Date.now()-lastMove<40)return;
 lastMove=Date.now();send({type:"mouseMoved",...coords(e),button:pressed?"left":"none"});});
view.addEventListener("wheel",e=>{send({type:"mouseWheel",...coords(e),
 deltaX:e.deltaX,deltaY:e.deltaY});e.preventDefault();},{passive:false});
view.addEventListener("keydown",e=>{
 if(e.ctrlKey||e.altKey||e.metaKey)return;
 const keys={Enter:13,Tab:9,Backspace:8,Delete:46,Escape:27,ArrowLeft:37,
 ArrowRight:39,ArrowUp:38,ArrowDown:40,Home:36,End:35};
 if(e.key.length===1){send({type:"insertText",text:e.key});e.preventDefault();}
 else if(keys[e.key]){send({type:"rawKeyDown",key:e.key,windowsVirtualKeyCode:keys[e.key]});
 send({type:"keyUp",key:e.key,windowsVirtualKeyCode:keys[e.key]});e.preventDefault();}
});
</script></html>"""


def _exact(sock: socket.socket, count: int) -> bytes:
    out = bytearray()
    while len(out) < count:
        chunk = sock.recv(count - len(out))
        if not chunk:
            raise ConnectionError("WebView2 closed the debugging connection.")
        out.extend(chunk)
    return bytes(out)


class CDP:
    """Small persistent, locked stdlib CDP WebSocket client."""

    def __init__(self, port: int):
        self.port = port
        self.sock: socket.socket | None = None
        self.lock = threading.RLock()
        self.id = 0

    def _connect(self):
        with urlopen(f"http://127.0.0.1:{self.port}/json/list", timeout=3) as response:
            targets = json.load(response)
        candidates = [x for x in targets if x.get("type") == "page"
                      and isinstance(x.get("webSocketDebuggerUrl"), str)]
        if not candidates:
            raise RuntimeError("No WebView2 page target. Keep the original NeuralHub manager running with --neuralhub-webview-debug-port.")
        # Prefer the publisher's page rather than DevTools or browser internals.
        target = next((x for x in candidates if "neuralhub" in (
            str(x.get("title",""))+" "+str(x.get("url",""))).lower()), candidates[0])
        url = urlsplit(target["webSocketDebuggerUrl"])
        if url.scheme != "ws" or url.hostname not in ("127.0.0.1", "localhost") or url.port != self.port:
            raise RuntimeError("Refusing non-local Chromium debugging target.")
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.settimeout(8)
        nonce = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {url.path}?{url.query} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {nonce}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(request.encode("ascii"))
        headers = bytearray()
        while b"\r\n\r\n" not in headers and len(headers) < 8192:
            headers.extend(_exact(sock, 1))
        expected = base64.b64encode(hashlib.sha1(
            (nonce+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
        ).digest()).decode()
        if not headers.startswith(b"HTTP/1.1 101") or expected.encode() not in headers:
            sock.close()
            raise ConnectionError("WebView2 refused localhost CDP WebSocket.")
        self.sock = sock

    def _send(self, payload: bytes, opcode: int = 1):
        if not self.sock:
            self._connect()
        mask = os.urandom(4)
        head = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126: head.append(0x80 | n)
        elif n <= 65535: head.append(0x80 | 126); head.extend(struct.pack("!H",n))
        else: head.append(0x80 | 127); head.extend(struct.pack("!Q",n))
        self.sock.sendall(bytes(head)+mask+bytes(v ^ mask[i%4] for i,v in enumerate(payload)))

    def _recv(self) -> dict:
        if not self.sock: raise ConnectionError("CDP not connected.")
        parts = bytearray()
        collecting = False
        while True:
            a,b = _exact(self.sock,2)
            opcode = a & 15
            fin = bool(a & 0x80)
            length = b & 127
            if length == 126: length = struct.unpack("!H",_exact(self.sock,2))[0]
            elif length == 127: length = struct.unpack("!Q",_exact(self.sock,8))[0]
            if length > MAX_MESSAGE or len(parts) + length > MAX_MESSAGE:
                raise ValueError("Chromium CDP message too large.")
            mask = _exact(self.sock,4) if b & 0x80 else None
            raw = _exact(self.sock,length)
            if mask: raw = bytes(v^mask[i%4] for i,v in enumerate(raw))
            if opcode == 9:
                self._send(raw, opcode=10)  # all client frames, even pong, must be masked
                continue
            if opcode == 8: raise ConnectionError("CDP WebSocket closed.")
            if opcode == 1:
                parts.clear()
                collecting = True
            elif opcode != 0 or not collecting:
                continue
            parts.extend(raw)
            if fin:
                return json.loads(parts)

    def call(self, method: str, params: dict | None = None) -> dict:
        with self.lock:
            self.id += 1
            id_ = self.id
            message = json.dumps({"id":id_,"method":method,"params":params or {}})
            try:
                self._send(message.encode())
                for _ in range(120):
                    response = self._recv()
                    if response.get("id") != id_: continue
                    if "error" in response: raise RuntimeError(str(response["error"])[:400])
                    return response.get("result",{})
                raise RuntimeError("Too many unsolicited CDP events.")
            except (OSError,ConnectionError,ValueError):
                if self.sock: self.sock.close()
                self.sock = None
                raise


def serve(cdp_port: int, listen_port: int, open_browser: bool):
    cdp = CDP(cdp_port)
    # Check connection and page target before starting the mirror UI.
    cdp.call("Page.enable")
    token = secrets.token_urlsafe(24)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass
        def _out(self, status: int, data: bytes, mime: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type",mime)
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","no-referrer")
            if extra:
                for k,v in extra.items(): self.send_header(k,str(v))
            self.end_headers();self.wfile.write(data)
        def _path(self):
            return self.path.split("?",1)[0].removeprefix("/"+token+"/")
        def _authorized(self):
            if not self.path.startswith("/"+token+"/"):
                self._out(404,b"Not found", "text/plain")
                return False
            return True
        def do_GET(self):
            if not self._authorized():return
            route=self._path()
            if route=="":self._out(200,HTML.encode(),"text/html; charset=utf-8");return
            if route!="frame":self._out(404,b"Not found","text/plain");return
            try:
                size=cdp.call("Runtime.evaluate",{"expression":"({width:innerWidth,height:innerHeight})","returnByValue":True})
                dims=size.get("result",{}).get("value",{})
                frame=cdp.call("Page.captureScreenshot",{"format":"jpeg","quality":80,"captureBeyondViewport":False})
                raw=base64.b64decode(frame["data"],validate=True)
                if len(raw)>MAX_FRAME:raise ValueError("Screenshot too large.")
                self._out(200,raw,"image/jpeg",{
                    "X-View-Width":dims.get("width",1),"X-View-Height":dims.get("height",1)})
            except (KeyError,ValueError,RuntimeError,OSError) as exc:
                self._out(503,("CDP frame unavailable: "+str(exc)[:350]).encode(),"text/plain")
        def do_POST(self):
            if not self._authorized():return
            if self._path()!="event":self._out(404,b"Not found","text/plain");return
            try:
                length=int(self.headers.get("Content-Length","0"))
                if not 1<=length<=2048:raise ValueError("Invalid input size.")
                event=json.loads(self.rfile.read(length))
                kind=event.get("type")
                if kind=="insertText":
                    text=event.get("text","")
                    if not isinstance(text,str) or len(text)>12:raise ValueError("Invalid text.")
                    cdp.call("Input.insertText",{"text":text})
                elif kind in ("mousePressed","mouseReleased","mouseMoved","mouseWheel"):
                    data={"type":kind,"x":float(event["x"]),"y":float(event["y"])}
                    if not (0<=data["x"]<=16000 and 0<=data["y"]<=16000):
                        raise ValueError("Invalid coordinates.")
                    if kind=="mouseWheel":
                        data["deltaX"]=float(event.get("deltaX",0))
                        data["deltaY"]=float(event.get("deltaY",0))
                    else:
                        data["button"]=event.get("button","none")
                        data["clickCount"]=min(int(event.get("clickCount",1)),3)
                    cdp.call("Input.dispatchMouseEvent",data)
                elif kind in ("rawKeyDown","keyUp"):
                    key=event.get("key","")
                    code=int(event.get("windowsVirtualKeyCode",0))
                    if not isinstance(key,str) or len(key)>30 or not 1<=code<=255:
                        raise ValueError("Invalid key.")
                    cdp.call("Input.dispatchKeyEvent",{
                        "type":kind,"key":key,"windowsVirtualKeyCode":code})
                else:raise ValueError("Unsupported input.")
                self._out(200,b"{}","application/json")
            except (ValueError,KeyError,TypeError,RuntimeError,OSError) as exc:
                self._out(400,str(exc)[:240].encode(),"text/plain")
    server=ThreadingHTTPServer(("127.0.0.1",listen_port),Handler)
    url=f"http://127.0.0.1:{server.server_port}/{token}/"
    print("NeuralHub genuine WebView2 browser mirror:",url,flush=True)
    print("Local only. It can control the vendor manager; close both programs after use.",flush=True)
    if open_browser:webbrowser.open(url)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        server.server_close()
        if cdp.sock: cdp.sock.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cdp-port",type=int,default=19327)
    parser.add_argument("--port",type=int,default=0,help="Local mirror HTTP port; 0=automatic")
    parser.add_argument("--no-browser",action="store_true")
    args=parser.parse_args()
    if not(1024<=args.cdp_port<=65535) or not(0<=args.port<=65535):
        parser.error("Ports must be local and in valid ranges.")
    try:serve(args.cdp_port,args.port,not args.no_browser)
    except (OSError,ValueError,RuntimeError) as e:
        parser.exit(1,f"NeuralHub WebView2 mirror could not connect: {e}\n")


if __name__=="__main__":
    main()
