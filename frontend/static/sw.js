const CACHE = "one-question-v1";
const CORE = [
	"/",
	"/static/styles.css",
	"/static/app.js",
	"/static/manifest.webmanifest",
	"/static/icon.svg",
];

self.addEventListener("install", (event) => {
	event.waitUntil(
		caches
			.open(CACHE)
			.then((cache) => cache.addAll(CORE))
			.then(() => self.skipWaiting())
	);
});

self.addEventListener("activate", (event) => {
	event.waitUntil(
		caches
			.keys()
			.then((keys) =>
				Promise.all(keys.map((k) => (k === CACHE ? null : caches.delete(k))))
			)
			.then(() => self.clients.claim())
	);
});

self.addEventListener("fetch", (event) => {
	const req = event.request;
	const url = new URL(req.url);

	if (url.origin !== location.origin) return;

	if (url.pathname.startsWith("/api/")) {
		event.respondWith(
			fetch(req)
				.then((res) => {
					const copy = res.clone();
					caches.open(CACHE).then((c) => c.put(req, copy));
					return res;
				})
				.catch(() => caches.match(req))
		);
		return;
	}

	event.respondWith(
		caches.match(req).then(
			(hit) =>
				hit ||
				fetch(req).then((res) => {
					const copy = res.clone();
					caches.open(CACHE).then((c) => c.put(req, copy));
					return res;
				})
		)
	);
});

self.addEventListener("push", (event) => {
    let data = {};
    if (event.data) {
        try {
            data = event.data.json();
        } catch(e) {
            data = { body: event.data.text() };
        }
    }
    
    const title = data.title || "One Question";
    const options = {
        body: data.body || "Check out this week's question.",
        icon: "/static/icon.svg",
        badge: "/static/icon.svg",
        vibrate: [100, 50, 100],
        data: { url: "/" } 
    };

    event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
    event.notification.close();
    event.waitUntil(
        clients.matchAll({ type: "window" }).then((clientList) => {
            for (const client of clientList) {
                if (client.url === "/" && "focus" in client)
                    return client.focus();
            }
            if (clients.openWindow) return clients.openWindow("/");
        })
    );
});
