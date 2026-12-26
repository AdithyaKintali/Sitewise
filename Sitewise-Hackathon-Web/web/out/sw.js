const shell='sitewise-shell-v12'
self.addEventListener('install',event=>event.waitUntil((async()=>{
 const cache=await caches.open(shell)
 await cache.addAll(['/','/manifest.webmanifest','/icon-192.png','/icon-512.png','/cranes.webp'])
 const html=await (await cache.match('/')).text()
 const assets=[...html.matchAll(/(?:src|href)="(\/_next\/static\/[^"]+)"/g)].map(m=>m[1])
 await cache.addAll([...new Set(assets)])
 await self.skipWaiting()
})()))
self.addEventListener('activate',event=>event.waitUntil((async()=>{
 for(const key of await caches.keys())if(key.startsWith('sitewise-shell-')&&key!==shell)await caches.delete(key)
 await self.clients.claim()
})()))
self.addEventListener('fetch',event=>{
 const request=event.request
 const url=new URL(request.url)
 if(request.method!=='GET'||url.origin!==location.origin||url.pathname.startsWith('/api/'))return
 if(request.mode==='navigate'){
  event.respondWith(fetch(request).catch(()=>caches.match('/')))
 }else if(url.pathname.startsWith('/_next/static/')||['/cranes.webp','/icon-192.png','/icon-512.png','/manifest.webmanifest'].includes(url.pathname)){
  event.respondWith(caches.match(request).then(hit=>hit||fetch(request)))
 }
})
