/* Shop-Zentrale Handy-App: offline verfügbar. Erst aus dem Speicher laden (schnell, auch ohne Netz),
   im Hintergrund immer frisch vom Server holen (ohne Browser-Zwischenspeicher). */
const C='zentrale-v3';
const FILES=['./','./index.html','./manifest.webmanifest','./icon-180.png','./icon-192.png','./icon-512.png'];
self.addEventListener('install',e=>{e.waitUntil(caches.open(C).then(c=>Promise.all(FILES.map(f=>fetch(new Request(f,{cache:'reload'})).then(r=>{if(r.ok)return c.put(f,r)}).catch(()=>{})))).then(()=>self.skipWaiting()))});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim()))});
self.addEventListener('message',e=>{if(e.data==='refresh')e.waitUntil(caches.open(C).then(c=>fetch(new Request('./index.html',{cache:'reload'})).then(r=>{if(r.ok)return c.put('./index.html',r)})))});
self.addEventListener('fetch',e=>{const r=e.request;if(r.method!=='GET')return;const u=new URL(r.url);if(u.origin!==location.origin)return;
 if(u.pathname.endsWith('version.json'))return;
 const nav=r.mode==='navigate';const key=nav?'./index.html':r;
 e.respondWith(caches.open(C).then(async c=>{const hit=await c.match(key,{ignoreSearch:true});
  const net=fetch(nav?new Request('./index.html',{cache:'no-cache'}):r).then(res=>{if(res&&res.ok)c.put(key,res.clone());return res}).catch(()=>null);
  if(hit){e.waitUntil(net);return hit}const res=await net;return res||new Response('Offline',{status:503})}))});
