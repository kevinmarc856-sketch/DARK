"""
Application installable : nom, couleurs et icône « D » que le téléphone utilise quand on installe le site.
Les icônes sont écrites ici en texte pour ne pas avoir d'images à envoyer sur GitHub.
"""

import base64
import json

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse

import comptes

ICONES = {
  "192": (
    "iVBORw0KGgoAAAANSUhEUgAAAMAAAADACAMAAABlApw1AAAAkFBMVEUODhAVFRdEREg2NjkuLjAmJymnqrDZ2+DGyM2HipFhY2jV19zLzdKTlZpVVlmChYyXmqEfHyHO0NVwcnYPEBKd"
    "oKiytLh+gouNkZoWDhGKESCFER/IEydHDxcoDhPiFCqbEiG1EiXZEylpEBt5e4K6vMFeX2RaEBlHEBa+wMZ3EB01DxSpEiM/EBY+PkEfICKQAN30AAAEaUlEQVR42u2bUXOqMBCFQURE"
    "tCggqLWm0lrb2nvv//93d0DAJGASnzadOd8jAzN7yJ7NJgTHAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAADAEHekxRv7LnWYCiaBCdNJOBtThzqMFxkpqJgvnmwcioWxgEpDbN84jM2H"
    "oCJaetQRy8QPCQiCKLQskVbJgwqC6RN1zCLpowKCIM6og+Zxp48rWFuVRrPpHeZJdM/iuU8dNce4uE+8WU6mQypym8YgLdTEy7yvYWKRAjcudMTruawgpAp3u9vKl560AoqiWMv1lqya"
    "Pu9fpCuZfgiqUZiIiZRQGfnA2LN0aWQioCg2Yh4tiQQ4r4wdD+IloyEoilCcM0ZEAl4YY+WbcMmfDZCm72EopdFJqKVUM/KRMcZet0b3+h9hfFcB1RCcKwFs/2l4+yrlxiH+4lsKIgHb"
    "fa2A7cwGwXHc9DYKMVdOI6pC9H0VwI4X0yfGt0HYcNU0JRJwKBsF5bfpI9l7p4DbCciJBFSVtOHnYPrMrEsibjqgyqFLJ8DcyzcFy5uAGZGAayVtMCyojtNl0a0SLagEnDkBbP/H8Kmw"
    "NwQnKgHOnldg6mW/VdC1FBHZsuCbCRzNvJz2CtFfKgHbUlRQnk2ecpshCLu5gG6PZcckjLycyjYmK0PVskCit9AZ4F8s5RDVXOw4zk9PQW+hM0CTQxvypbHjfPYFGHi5zaGIeiKQK2nr"
    "5TfNQ55USCkFvLEhNF5uNwByCwTIldSsOQpFF1MKcJ7ZMMqFTiNgTW/ioUra9th6AUv6MiosC0RUSSTVUbqJzGk2WIZSSPWMJID4c81xKP69sg4tY0EA1c5Kw3kg/lK5OsiSKN9wAoi/"
    "dGwHJjP12sAP6k/3cWPihDb+3rKg6ibUDzw1C5kv4m2JloM8mZWarSLpuzLpNFAjV1JdL3QSBdBWUadfSX80t3vSZxr6wxNiHSp17XQhxj+lDl9eWeoWxq70rY+0lbsiTGWvurvlcwkW"
    "HJvgq9Bet6yXB4BuV6jjwg+AdpdUPptD9pnvBu/hne7mUWRfBu0eSCBfPtcyp88gzsOlbofXzaX4iRczV24e1u3vur0jmmRfyDhuHtb0cAPxW9AHcR7W9XDeqRc/2VkJns7D6h4uSwcO"
    "PdnggM7D6h5ulPfDD6YWlKDOw6oeLhsNHrCOiBfDV1oP3+/hvPTOocaYOvaas6KHy/xRurh7JNOSQ3+7bgrOFjnP6WuuPFQ9p1/I1By7Hm4WPIIdBmg9XPVwq65PNjnNHlnQxNVcuh4u"
    "7GIzEBB9UAfecm57OOlHDrUIa97/1cNVD5flgTmJLfl/9XDdwz3iYKuOfZfXHm41Nw7frv83Lk0PFxrHf7IofWoP1z2c8a9YSWrT6688XPdwpg5OYpuyv+ZY93BmDj7Z9vYr6h7OxMHz"
    "kOxUkIptvY2ic3A0ST2rflqSUDg4ydfxh9XBV4x/5U+4AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAOD38B9mCMwjRDesxQAAAABJRU5ErkJggg=="),
  "512": (
    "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"
    "ANDc/wkhYDjF9P60AAAAAElFTkSuQmCC"),
}

# Petit programme gardé par le téléphone : il ouvre le site sans Internet et affiche les notifications
SERVICE = """
const CACHE = "site-v1", NOM = __NOM__;
const PAGE = `<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Hors ligne</title>
<body style="margin:0;height:100vh;display:grid;place-items:center;background:#0e0e10;color:#f1f1f4;font:16px sans-serif;text-align:center">
<div><p>Pas de connexion Internet.</p><button onclick="location.reload()" style="padding:10px 18px;border:0;border-radius:9px;background:#e3142b;color:#fff;font-size:16px">Réessayer</button></div>`;
const garder = async (cle, adresse) => { const r = await fetch(adresse, { cache: "no-cache" }); if (r.ok) await (await caches.open(CACHE)).put(cle, r); };
self.addEventListener("install", (e) => { self.skipWaiting();
  e.waitUntil(Promise.allSettled([garder("/", "/"), garder("/icone-192.png", "/icone-192.png"), garder("/manifest.webmanifest", "/manifest.webmanifest")])); });
self.addEventListener("activate", (e) => e.waitUntil((async () => {
  for (const c of await caches.keys()) if (c !== CACHE) await caches.delete(c);
  await self.clients.claim();
})()));
// Toujours la dernière version du site ; la copie sert sans Internet, ou si le serveur met plus de 6 secondes
async function ouvrir(e) {
  const copie = await caches.match("/");
  const reseau = fetch(e.request).then(async (r) => {
    if (r.ok && (r.headers.get("content-type") || "").includes("text/html")) await (await caches.open(CACHE)).put("/", r.clone());
    return r;
  });
  e.waitUntil(reseau.catch(() => {}));
  try {
    const r = await (copie ? Promise.race([reseau, new Promise((_, non) => setTimeout(() => non(new Error("lent")), 6000))]) : reseau);
    return copie && r.status >= 500 ? copie : r;
  } catch (x) { return copie || new Response(PAGE, { headers: { "Content-Type": "text/html; charset=utf-8" } }); }
}
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  if (e.request.mode === "navigate") { if (u.pathname === "/") e.respondWith(ouvrir(e)); return; }
  // Jamais les adresses /api : les comptes et les réponses ne sont pas copiés ici
  if (u.pathname.startsWith("/icone-") || u.pathname === "/manifest.webmanifest")
    e.respondWith(fetch(e.request).catch(async () => (await caches.match(u.pathname)) || Response.error()));
});
self.addEventListener("push", (e) => e.waitUntil(self.registration.showNotification(NOM + " a répondu", {
  body: "Touche ici pour lire la réponse.", icon: "/icone-192.png", badge: "/icone-192.png", tag: "reponse", renotify: true, lang: "fr" })));
self.addEventListener("notificationclick", (e) => { e.notification.close(); e.waitUntil((async () => {
  const pages = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  if (pages.length) return pages[0].focus();
  return self.clients.openWindow("/");
})()); });
"""


def installer(app: FastAPI) -> None:
    @app.get("/manifest.webmanifest")
    async def manifeste():
        return JSONResponse({
            "id": "/", "name": comptes.NOM_IA, "short_name": comptes.NOM_IA[:12], "description": "Assistant IA",
            "lang": "fr", "start_url": "/", "scope": "/", "display": "standalone",
            "background_color": "#0e0e10", "theme_color": "#0e0e10",
            "icons": [{"src": f"/icone-{t}.png", "sizes": f"{t}x{t}", "type": "image/png", "purpose": usage}
                      for t in ICONES for usage in ("any", "maskable")],
        }, media_type="application/manifest+json")

    @app.get("/icone-{taille}.png")
    async def icone(taille: str):
        if taille not in ICONES:
            return Response(status_code=404)
        return Response(base64.b64decode(ICONES[taille]), media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})

    @app.get("/sw.js")
    async def service():
        return Response(SERVICE.replace("__NOM__", json.dumps(comptes.NOM_IA)), media_type="text/javascript", headers={"Cache-Control": "no-cache"})
