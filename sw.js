/* Shop-Zentrale Handy-App: offline verfügbar. Erst aus dem Speicher laden (schnell, auch ohne Netz),
   im Hintergrund die neueste Version holen – die gilt dann beim nächsten Öffnen. */
const C='zentrale-v1';
const FILES=['./','./index.html','./manifest.webmanifest','./icon-180.png','./icon-192.png','./icon-512.png'];
self.addEventListener('install',e=>{e.waitUntil(caches.open(C).then(c=>c.addAll(FILES)).then(()=>self.skipWaiting()))});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',e=>{const r=e.request;if(r.method!=='GET')return;const u=new URL(r.url);if(u.origin!==location.origin)return;
 const key=r.mode==='navigate'?'./index.html':r;
 e.respondWith(caches.open(C).then(async c=>{const hit=await c.match(key,{ignoreSearch:true});
  const net=fetch(r).then(res=>{if(res&&res.ok)c.put(key,res.clone());return res}).catch(()=>null);
  if(hit){e.waitUntil(net);return hit}const res=await net;return res||new Response('Offline',{status:503})}))});
