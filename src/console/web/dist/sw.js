'use strict'

// Retire the old root worker without caching or intercepting any request.
self.addEventListener('install', event => event.waitUntil(self.skipWaiting()))
self.addEventListener('activate', event => event.waitUntil((async () => {
  try {
    await caches.delete('vl-console-v1')
  } finally {
    await self.registration.unregister()
  }
})()))
