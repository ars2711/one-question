const Prefs = {
	getCookie(name) {
		const match = document.cookie.match(
			new RegExp(
				"(?:^|; )" +
					name.replace(/[-.$?*|{}()\[\]\\/+^]/g, "\\$&") +
					"=([^;]*)",
			),
		);
		return match ? decodeURIComponent(match[1]) : "";
	},
	setCookie(name, value, days) {
		const d = new Date();
		d.setTime(d.getTime() + days * 24 * 60 * 60 * 1000);
		document.cookie = `${name}=${encodeURIComponent(
			value,
		)}; expires=${d.toUTCString()}; path=/; SameSite=Lax`;
	},
	get(key, fallback) {
		const c = this.getCookie(`oq_${key}`);
		if (c) return c;
		const ls = localStorage.getItem(key);
		return ls || fallback;
	},
	set(key, value) {
		if (value === null || value === undefined) return;
		localStorage.setItem(key, value);
		this.setCookie(`oq_${key}`, value, 180);
	},
};

function escapeHtml(s) {
	return (s || "")
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/"/g, "&quot;")
		.replace(/'/g, "&#039;");
}

const App = {
	state: {
		mode: Prefs.get("mode", "dark"),
		theme: Prefs.get("theme", "normal"),
		qType: "free_text",
		selectedOption: null,
		userHasAnswered: false,
		expiresAt: null,
		whereYouStand: null,
		lang: Prefs.get("lang", ""),
	},

	init() {
		this.migratePrefs();

        // Auto-detect mode if not set
        const savedMode = Prefs.get("mode", null);
        if (!savedMode) {
             if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
                 this.state.mode = "light";
             } else {
                 this.state.mode = "dark";
             }
        }
        
        // Auto-detect lang if not set
        const savedLang = Prefs.get("lang", null);
        if (!savedLang) {
            const browserLang = (navigator.language || "en").toLowerCase();
            // simple match for first 2 chars
            const short = browserLang.substring(0, 2);
            const supported = ["en", "de", "pt", "hi", "ar", "ur"];
            if (supported.includes(short)) {
                this.state.lang = short;
            } else {
                this.state.lang = "en";
            }
        } else {
            this.state.lang = savedLang;
        }

        // 1. Detect if we should show landing (which pauses everything)
        // Check session storage
        const hasSeen = sessionStorage.getItem("seenLanding");
        const shouldShowLanding = !hasSeen;

		this.applyMode(this.state.mode);
		this.applyTheme(this.state.theme);

		this.bindEvents();
		this.initI18n();
		this.initGeoLists();
		this.initPwa();
        
        // Start loading data immediately in the background
        this.loadData();

        if (shouldShowLanding) {
             document.body.classList.add("no-scroll");
             const overlay = document.getElementById("landing-overlay");
             if (overlay) overlay.classList.remove("hidden");
             
             // Wait for user to enter
             const entBtn = document.getElementById("enter-btn");
             if (entBtn) {
                 entBtn.addEventListener("click", () => {
                     this.closeLanding(overlay);
                 });
             }
        } else {
             const overlay = document.getElementById("landing-overlay");
             if(overlay) overlay.style.display = "none";
             this.initMotion();
        }
	},

    closeLanding(overlay) {
        overlay.classList.add("hidden");
        document.body.classList.remove("no-scroll");
        sessionStorage.setItem("seenLanding", "true");
        // Start app / animations after transition
        setTimeout(() => {
            overlay.style.display = "none";
            this.initMotion();
        }, 800);
    },

    startMainApp() {
        this.initMotion();
        this.loadData();
    },

	migratePrefs() {
		const legacy = Prefs.get("theme", "");
		if (!legacy) return;

		if (legacy === "dark") {
			this.state.mode = "dark";
			this.state.theme = "normal";
			Prefs.set("mode", "dark");
			Prefs.set("theme", "normal");
			return;
		}

		if (legacy === "light") {
			this.state.mode = "light";
			this.state.theme = "normal";
			Prefs.set("mode", "light");
			Prefs.set("theme", "normal");
			return;
		}

		if (legacy === "pulse") {
			this.state.theme = "coder";
			Prefs.set("theme", "coder");
			return;
		}

		if (legacy === "serif") {
			this.state.theme = "serif";
			Prefs.set("theme", "serif");
			return;
		}
	},

	bindEvents() {
		const themeBtn = document.getElementById("theme-toggle");
		if (themeBtn) {
			themeBtn.addEventListener("click", () => {
				const themes = ["normal", "coder", "serif"];
				const nextIdx = (themes.indexOf(this.state.theme) + 1) % themes.length;
				this.applyTheme(themes[nextIdx]);
			});
		}

		const modeBtn = document.getElementById("mode-toggle");
		if (modeBtn) {
			modeBtn.addEventListener("click", () => {
				this.applyMode(this.state.mode === "light" ? "dark" : "light");
			});
		}

		const installBtn = document.getElementById("install-btn");
		if (installBtn) {
			installBtn.addEventListener("click", async () => {
				if (!this.deferredInstallPrompt) return;
				this.deferredInstallPrompt.prompt();
				await this.deferredInstallPrompt.userChoice.catch(() => null);
				this.deferredInstallPrompt = null;
				installBtn.classList.add("hidden");
			});
		}

		const langSelect = document.getElementById("language-select");
		if (langSelect) {
			langSelect.addEventListener("change", () => {
				this.state.lang = langSelect.value;
				Prefs.set("lang", this.state.lang);
				this.applyI18n();
                this.loadData(); // Re-fetch data to get translated question
			});
		}

		const textarea = document.getElementById("response-input");
		if (textarea) {
			textarea.addEventListener("input", (e) => {
				document.getElementById("char-current").textContent =
					e.target.value.length;
			});
		}

		document.getElementById("response-form").addEventListener("submit", (e) => {
			e.preventDefault();
			this.submitResponse();
		});

		document
			.getElementById("scroll-to-results")
			.addEventListener("click", () => {
				document
					.getElementById("results-section")
					.scrollIntoView({ behavior: "smooth" });
			});

        const scrollToSub = document.getElementById("scroll-to-subscribe");
        if (scrollToSub) {
            scrollToSub.addEventListener("click", () => {
                const subSection = document.getElementById("subscribe-heading")?.closest("section");
                if (subSection) subSection.scrollIntoView({ behavior: "smooth" });
                 // Focus on email input
                 setTimeout(() => document.getElementById("sub-email")?.focus(), 500);
            });
        }

		const suggestForm = document.getElementById("suggest-form");
		if (suggestForm) {
			suggestForm.addEventListener("submit", (e) => {
				e.preventDefault();
				this.submitSuggestion();
			});
		}

        const subForm = document.getElementById("subscribe-form");
        if (subForm) {
            subForm.addEventListener("submit", (e) => {
                e.preventDefault();
                this.submitSubscription();
            });
        }

        const pushBtn = document.getElementById("push-btn");
        if (pushBtn) {
            pushBtn.addEventListener("click", () => {
                this.enablePushNotifications();
            });
        }
	},

	applyMode(mode) {
		const m = mode === "light" ? "light" : "dark";
		this.state.mode = m;
		document.documentElement.setAttribute("data-mode", m);
		Prefs.set("mode", m);
		this.updateFavicon();
		if (window.barChart) this.renderCharts(this.lastChartData);
	},

	applyTheme(theme) {
		const t = ["normal", "coder", "serif"].includes(theme) ? theme : "normal";
		this.state.theme = t;
		document.documentElement.setAttribute("data-theme", t);
		Prefs.set("theme", t);
		this.updateFavicon();
		if (window.barChart) this.renderCharts(this.lastChartData);
	},

	updateFavicon() {
		const link = document.getElementById("favicon");
		if (!link) return;

		const root = document.documentElement;
		const theme = root.getAttribute("data-theme") || "normal";
		const mode = root.getAttribute("data-mode") || "dark";
		const style = getComputedStyle(document.body);
		const primary = (
			style.getPropertyValue("--primary-color") || "#3b82f6"
		).trim();
		const accent = (
			style.getPropertyValue("--logo-accent") || "#8b5cf6"
		).trim();
		const bg = (style.getPropertyValue("--bg-page") || "#0f1115").trim();

		// Keep browser UI theming in sync with the active theme.
		const themeMeta = document.querySelector('meta[name="theme-color"]');
		if (themeMeta) themeMeta.setAttribute("content", bg);
		const msTile = document.querySelector(
			'meta[name="msapplication-TileColor"]',
		);
		if (msTile) msTile.setAttribute("content", bg);
		const statusBar = document.querySelector(
			'meta[name="apple-mobile-web-app-status-bar-style"]',
		);
		if (statusBar) {
			statusBar.setAttribute(
				"content",
				mode === "light" ? "default" : "black-translucent",
			);
		}
		const maskIcon = document.querySelector('link[rel="mask-icon"]');
		if (maskIcon && primary) maskIcon.setAttribute("color", primary);

		let fontFamily = "system-ui, -apple-system, Segoe UI, Roboto, Arial";
		if (theme === "coder") {
			fontFamily = "Courier New, monospace";
		} else if (theme === "serif") {
			// SVG can’t reliably embed web fonts, so fall back to system serif.
			fontFamily = "Georgia, Times New Roman, serif";
		}

		const svg =
			`<?xml version="1.0" encoding="UTF-8"?>` +
			`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">` +
			`<defs>` +
			`<linearGradient id="g" x1="0" y1="0" x2="1" y2="1">` +
			`<stop offset="0%" stop-color="${primary}"/>` +
			`<stop offset="100%" stop-color="${accent}"/>` +
			`</linearGradient>` +
			`</defs>` +
			`<rect width="64" height="64" rx="14" fill="${bg}"/>` +
			`<text x="32" y="41" text-anchor="middle" font-size="26" font-family="${fontFamily}" font-weight="800" fill="url(#g)">1Q</text>` +
			`</svg>`;

		link.href = `data:image/svg+xml,${encodeURIComponent(svg)}`;
	},

	initMotion() {
		if (window.AOS && typeof window.AOS.init === "function") {
			window.AOS.init({
				once: true,
				offset: 10,
				duration: 650,
				easing: "ease-out-quart",
			});
		}
	},

	initPwa() {
		if ("serviceWorker" in navigator) {
			navigator.serviceWorker.register("/static/sw.js")
            .then(reg => {
                if ('PushManager' in window) {
                   reg.pushManager.getSubscription().then(sub => {
                       if (!sub) {
                           const btn = document.getElementById("push-btn");
                           if(btn) btn.classList.remove("hidden");
                       }
                   });
                }
            })
            .catch(() => null);
		}

		window.addEventListener("beforeinstallprompt", (e) => {
			e.preventDefault();
			this.deferredInstallPrompt = e;
			const installBtn = document.getElementById("install-btn");
			if (installBtn) installBtn.classList.remove("hidden");
		});

		window.addEventListener("appinstalled", () => {
			const installBtn = document.getElementById("install-btn");
			if (installBtn) installBtn.classList.add("hidden");
			this.deferredInstallPrompt = null;
		});
	},

	initI18n() {
		this.i18n = {
			en: {
				appTitle: "One Question",
                lndTitle: "One Question",
                lnd1: "In a world of noise, we seek signal.",
                lnd2: "Every Wednesday, a new question drops.",
                lnd3: "Your answer is anonymous. The insight is collective.",
                lndBtn: "Enter the Collective",
				language: "Language",
				installApp: "Install app",
				toggleMode: "Dark/Light",
				toggleTheme: "Theme",
				yourResponseLabel: "Your response",
				installApp: "Install app",
				toggleMode: "Dark/Light",
				toggleTheme: "Theme",
				yourResponseLabel: "Your response",
				countryLabel: "Country",
				cityLabel: "City",
				ageLabel: "Age",
				genderLabel: "Gender",
				questionSuggestionLabel: "Question suggestion",
				suggestedTypeLabel: "Suggested type",
				suggestedOptionsLabel: "Suggested options",
				locked: "Locked",
				thisWeek: "This Week",
				weekOf: "Week of",
				autoLang: "Auto",
				submit: "Submit Answer",
				privacy: "Anonymous. Aggregated. Safe.",
				resultsTitle: "The Collective Voice",
				resultsSubtitle: "Here’s where you stand among the community.",
				countdown: "Reveals in",
				endsAt: "Ends",
				low: "Low",
				high: "High",
				responsePlaceholder: "Speak your mind...",
				countryPlaceholder: "Country (optional)",
				cityPlaceholder: "City (optional)",
				agePlaceholder: "Age (optional)",
				genderPlaceholder: "Gender (optional)",
				unlockGate:
					"Unlock the community insights by sharing your honest answer first.",
				voicesHeard: "Voices Heard",
				topInsight: "Top Insight",
				whereYouFit: "Where you fit in",
				alreadyAnswered: "You’ve added your voice to the collective.",
				seeCompare: "See how you compare ↓",
				footer1: "One Question per week. See you next Wednesday.",
				footer2: "One Question. One Motto. One Earth.",
				demographics: "Optional demographics",
				demographicsNote: "Only aggregated counts are shown.",
				topCountries: "Top countries",
				topCities: "Top cities",
				gender: "Gender",
				age: "Age",
				suggestTitle: "Your Question",
				suggestNote:
					"No usernames. If your idea gets picked, you’ll never be identified.",
				suggestBtn: "Send idea",
				suggestPlaceholder:
					"What’s one question you’d love everyone to answer?",
				suggestType: "Type (optional)",
				typeFree: "Free text",
				typeMC: "Multiple choice",
				typeScale: "Scale (1–5)",
				suggestOptions: "Answer choices (optional)",
				enterCountry: "Enter your country",
				enterCity: "Enter your city",
				pleaseSelect: "Please make a selection.",
				pleaseChooseRating: "Please choose a rating.",
				submissionFailed: "Submission failed",
				networkError: "Network error",
				writeMore: "Write a bit more so we can understand it.",
				ideaFailed: "Could not send your idea.",
				ideaReceived: "Idea received. Thank you.",
				notEnoughData: "Not enough data yet",
				noMatches: "No matches",
				keepTypingHint: "Keep typing to use a custom value",
				majority: "You’re with the majority",
				minority: "You’re in the minority",
				alignMost: "You align most with",
				thanks: "Thanks for adding your voice.",
			},
			es: {
				appTitle: "Una Pregunta",
				language: "Idioma",
				installApp: "Instalar app",
				toggleMode: "Claro/Oscuro",
				toggleTheme: "Tema",
				yourResponseLabel: "Tu respuesta",
				countryLabel: "País",
				cityLabel: "Ciudad",
				ageLabel: "Edad",
				genderLabel: "Género",
				questionSuggestionLabel: "Sugerencia de pregunta",
				suggestedTypeLabel: "Tipo sugerido",
				suggestedOptionsLabel: "Opciones sugeridas",
				locked: "Bloqueado",
				thisWeek: "Esta semana",
				weekOf: "Semana de",
				autoLang: "Auto",
				submit: "Enviar respuesta",
				privacy: "Anónimo. Agregado. Seguro.",
				resultsTitle: "La voz colectiva",
				resultsSubtitle: "Así es cómo encajas en la comunidad.",
				countdown: "Se revela en",
				endsAt: "Termina",
				low: "Bajo",
				high: "Alto",
				responsePlaceholder: "Di lo que piensas...",
				countryPlaceholder: "País (opcional)",
				cityPlaceholder: "Ciudad (opcional)",
				agePlaceholder: "Edad (opcional)",
				genderPlaceholder: "Género (opcional)",
				unlockGate:
					"Desbloquea las ideas de la comunidad compartiendo primero tu respuesta honesta.",
				voicesHeard: "Voces escuchadas",
				topInsight: "Insight principal",
				whereYouFit: "Dónde encajas",
				alreadyAnswered: "Ya has aportado tu voz al colectivo.",
				seeCompare: "Ver cómo te comparas ↓",
				footer1: "Una pregunta por semana. Nos vemos el próximo miércoles.",
				footer2: "Una Pregunta. Un Lema. Una Tierra.",
				demographics: "Demografía opcional",
				demographicsNote: "Solo se muestran conteos agregados.",
				topCountries: "Países principales",
				topCities: "Ciudades principales",
				gender: "Género",
				age: "Edad",
				suggestTitle: "Tu pregunta",
				suggestNote:
					"Sin nombres de usuario. Si tu idea es elegida, nunca serás identificado.",
				suggestBtn: "Enviar idea",
				suggestPlaceholder: "¿Qué pregunta te gustaría que todos respondieran?",
				suggestType: "Tipo (opcional)",
				typeFree: "Texto libre",
				typeMC: "Opción múltiple",
				typeScale: "Escala (1–5)",
				suggestOptions: "Opciones de respuesta (opcional)",
				enterCountry: "Escribe tu país",
				enterCity: "Escribe tu ciudad",
				pleaseSelect: "Por favor, selecciona una opción.",
				pleaseChooseRating: "Por favor, elige una calificación.",
				submissionFailed: "No se pudo enviar",
				networkError: "Error de red",
				writeMore: "Escribe un poco más para que podamos entenderlo.",
				ideaFailed: "No se pudo enviar tu idea.",
				ideaReceived: "Idea recibida. Gracias.",
				notEnoughData: "Aún no hay suficientes datos",
				noMatches: "Sin coincidencias",
				keepTypingHint: "Sigue escribiendo para usar un valor personalizado",
				majority: "Estás con la mayoría",
				minority: "Estás en la minoría",
				alignMost: "Coincides más con",
				thanks: "Gracias por aportar tu voz.",
			},
			fr: {
				appTitle: "Une Question",
				language: "Langue",
				installApp: "Installer l’app",
				toggleMode: "Clair/Sombre",
				toggleTheme: "Thème",
				yourResponseLabel: "Votre réponse",
				countryLabel: "Pays",
				cityLabel: "Ville",
				ageLabel: "Âge",
				genderLabel: "Genre",
				questionSuggestionLabel: "Suggestion de question",
				suggestedTypeLabel: "Type suggéré",
				suggestedOptionsLabel: "Options suggérées",
				locked: "Verrouillé",
				thisWeek: "Cette semaine",
				weekOf: "Semaine du",
				autoLang: "Auto",
				submit: "Envoyer la réponse",
				privacy: "Anonyme. Agrégé. Sûr.",
				resultsTitle: "La voix collective",
				resultsSubtitle: "Voici où vous vous situez dans la communauté.",
				countdown: "Révèle dans",
				endsAt: "Se termine",
				low: "Faible",
				high: "Élevé",
				responsePlaceholder: "Exprimez-vous...",
				countryPlaceholder: "Pays (optionnel)",
				cityPlaceholder: "Ville (optionnel)",
				agePlaceholder: "Âge (optionnel)",
				genderPlaceholder: "Genre (optionnel)",
				unlockGate:
					"Débloquez les insights en partageant d’abord votre réponse honnête.",
				voicesHeard: "Voix entendues",
				topInsight: "Insight principal",
				whereYouFit: "Où vous vous situez",
				alreadyAnswered: "Vous avez ajouté votre voix au collectif.",
				seeCompare: "Voir votre comparaison ↓",
				footer1: "Une question par semaine. À mercredi prochain.",
				footer2: "Une Question. Une Devise. Une Terre.",
				demographics: "Données démographiques (optionnel)",
				demographicsNote: "Seuls des totaux agrégés sont affichés.",
				topCountries: "Pays principaux",
				topCities: "Villes principales",
				gender: "Genre",
				age: "Âge",
				suggestTitle: "Votre question",
				suggestNote:
					"Aucun nom d’utilisateur. Si votre idée est choisie, vous ne serez jamais identifié.",
				suggestBtn: "Envoyer",
				suggestPlaceholder:
					"Quelle question aimeriez-vous que tout le monde réponde ?",
				suggestType: "Type (optionnel)",
				typeFree: "Texte libre",
				typeMC: "Choix multiple",
				typeScale: "Échelle (1–5)",
				suggestOptions: "Choix de réponse (optionnel)",
				enterCountry: "Entrez votre pays",
				enterCity: "Entrez votre ville",
				pleaseSelect: "Veuillez faire une sélection.",
				pleaseChooseRating: "Veuillez choisir une note.",
				submissionFailed: "Échec de l’envoi",
				networkError: "Erreur réseau",
				writeMore: "Écrivez un peu plus pour que nous comprenions.",
				ideaFailed: "Impossible d’envoyer votre idée.",
				ideaReceived: "Idée reçue. Merci.",
				notEnoughData: "Pas encore assez de données",
				noMatches: "Aucun résultat",
				keepTypingHint:
					"Continuez à taper pour utiliser une valeur personnalisée",
				majority: "Vous êtes avec la majorité",
				minority: "Vous êtes dans la minorité",
				alignMost: "Vous vous alignez le plus avec",
				thanks: "Merci d’avoir ajouté votre voix.",
			},
			de: {
				appTitle: "Eine Frage",
				language: "Sprache",
				installApp: "App installieren",
				toggleMode: "Hell/Dunkel",
				toggleTheme: "Thema",
				yourResponseLabel: "Deine Antwort",
				countryLabel: "Land",
				cityLabel: "Stadt",
				ageLabel: "Alter",
				genderLabel: "Geschlecht",
				questionSuggestionLabel: "Frage vorschlagen",
				suggestedTypeLabel: "Vorgeschlagener Typ",
				suggestedOptionsLabel: "Vorgeschlagene Optionen",
				locked: "Gesperrt",
				thisWeek: "Diese Woche",
				weekOf: "Woche vom",
				autoLang: "Auto",
				submit: "Antwort senden",
				privacy: "Anonym. Aggregiert. Sicher.",
				resultsTitle: "Die kollektive Stimme",
				resultsSubtitle: "So stehst du in der Community.",
				countdown: "Wird angezeigt in",
				endsAt: "Endet",
				low: "Niedrig",
				high: "Hoch",
				responsePlaceholder: "Sag, was du denkst...",
				countryPlaceholder: "Land (optional)",
				cityPlaceholder: "Stadt (optional)",
				agePlaceholder: "Alter (optional)",
				genderPlaceholder: "Geschlecht (optional)",
				unlockGate:
					"Schalte Insights frei, indem du zuerst ehrlich antwortest.",
				voicesHeard: "Stimmen gehört",
				topInsight: "Top-Insight",
				whereYouFit: "Wo du stehst",
				alreadyAnswered: "Du hast deine Stimme hinzugefügt.",
				seeCompare: "Vergleichen ↓",
				footer1: "Eine Frage pro Woche. Bis nächsten Mittwoch.",
				footer2: "Eine Frage. Ein Motto. Eine Erde.",
				demographics: "Optionale Demografie",
				demographicsNote: "Es werden nur aggregierte Zahlen gezeigt.",
				topCountries: "Top-Länder",
				topCities: "Top-Städte",
				gender: "Geschlecht",
				age: "Alter",
				suggestTitle: "Deine Frage",
				suggestNote:
					"Keine Nutzernamen. Wenn deine Idee gewählt wird, wirst du nie identifiziert.",
				suggestBtn: "Idee senden",
				suggestPlaceholder: "Welche eine Frage sollen alle beantworten?",
				suggestType: "Typ (optional)",
				typeFree: "Freitext",
				typeMC: "Multiple Choice",
				typeScale: "Skala (1–5)",
				suggestOptions: "Antwortoptionen (optional)",
				enterCountry: "Gib dein Land ein",
				enterCity: "Gib deine Stadt ein",
				pleaseSelect: "Bitte wähle etwas aus.",
				pleaseChooseRating: "Bitte wähle eine Bewertung.",
				submissionFailed: "Senden fehlgeschlagen",
				networkError: "Netzwerkfehler",
				writeMore: "Schreib noch ein bisschen mehr, damit wir es verstehen.",
				ideaFailed: "Deine Idee konnte nicht gesendet werden.",
				ideaReceived: "Idee erhalten. Danke.",
				notEnoughData: "Noch nicht genug Daten",
				noMatches: "Keine Treffer",
				keepTypingHint: "Weiter tippen, um einen eigenen Wert zu verwenden",
				majority: "Du bist in der Mehrheit",
				minority: "Du bist in der Minderheit",
				alignMost: "Du passt am meisten zu",
				thanks: "Danke, dass du deine Stimme hinzugefügt hast.",
                lndTitle: "Eine Frage",
                lnd1: "In einer lauten Welt suchen wir das Wesentliche.",
                lnd2: "Jeden Mittwoch eine neue Frage.",
                lnd3: "Deine Antwort ist anonym. Die Erkenntnis ist kollektiv.",
                lndBtn: "Dem Kollektiv beitreten"
			},
            pt: {
                appTitle: "Uma Pergunta",
                language: "Idioma",
                installApp: "Instalar app",
                toggleMode: "Claro/Escuro",
                toggleTheme: "Tema",
                yourResponseLabel: "Sua resposta",
                countryLabel: "País",
                cityLabel: "Cidade",
                ageLabel: "Idade",
                genderLabel: "Gênero",
                questionSuggestionLabel: "Sugestão de pergunta",
                suggestedTypeLabel: "Tipo sugerido",
                suggestedOptionsLabel: "Opções sugeridas",
                locked: "Bloqueado",
                thisWeek: "Esta semana",
                weekOf: "Semana de",
                autoLang: "Auto",
                submit: "Enviar resposta",
                privacy: "Anônimo. Agregado. Seguro.",
                resultsTitle: "A voz coletiva",
                resultsSubtitle: "Veja como você se compara.",
                countdown: "Revela em",
                endsAt: "Termina",
                low: "Baixo",
                high: "Alto",
                responsePlaceholder: "Diga o que pensa...",
                countryPlaceholder: "País (opcional)",
                cityPlaceholder: "Cidade (opcional)",
                agePlaceholder: "Idade (opcional)",
                genderPlaceholder: "Gênero (opcional)",
                unlockGate: "Desbloqueie os insights compartilhando sua resposta honesta.",
                voicesHeard: "Vozes ouvidas",
                topInsight: "Insight principal",
                whereYouFit: "Onde você se encaixa",
                alreadyAnswered: "Você já contribuiu.",
                seeCompare: "Ver resultados ↓",
                footer1: "Uma pergunta por semana. Até quarta-feira.",
                footer2: "Uma Pergunta. Um Lema. Uma Terra.",
                demographics: "Demografia opcional",
                demographicsNote: "Apenas contagens agregadas.",
                topCountries: "Países principais",
                topCities: "Cidades principais",
                gender: "Gênero",
                age: "Idade",
                suggestTitle: "Sua pergunta",
                suggestNote: "Sem nomes. Se sua ideia for escolhida, você nunca será identificado.",
                suggestBtn: "Enviar ideia",
                suggestPlaceholder: "Qual pergunta você gostaria que todos respondessem?",
                suggestType: "Tipo (opcional)",
                typeFree: "Texto livre",
                typeMC: "Múltipla escolha",
                typeScale: "Escala (1–5)",
                suggestOptions: "Opções de resposta (opcional)",
                enterCountry: "Digite seu país",
                enterCity: "Digite sua cidade",
                pleaseSelect: "Selecione uma opção.",
                pleaseChooseRating: "Escolha uma classificação.",
                submissionFailed: "Falha no envio",
                networkError: "Erro de rede",
                writeMore: "Escreva um pouco mais.",
                ideaFailed: "Não foi possível enviar.",
                ideaReceived: "Ideia recebida. Obrigado.",
                notEnoughData: "Dados insuficientes",
                noMatches: "Sem correspondências",
                keepTypingHint: "Continue digitando...",
                majority: "Você está com a maioria",
                minority: "Você está na minoria",
                alignMost: "Você se alinha com",
                thanks: "Obrigado por participar.",
				lndTitle: "Uma Pergunta",
                lnd1: "Em um mundo barulhento, buscamos sinal.",
                lnd2: "Toda quarta-feira, uma nova pergunta.",
                lnd3: "Sua resposta é anônima. O insight é coletivo.",
                lndBtn: "Entrar no Coletivo"
            },
            hi: {
                appTitle: "एक प्रश्न",
                language: "भाषा",
                installApp: "ऐप इंस्टॉल करें",
                toggleMode: "लाइट/डार्क",
                toggleTheme: "थीम",
                yourResponseLabel: "आपकी प्रतिक्रिया",
                countryLabel: "देश",
                cityLabel: "शहर",
                ageLabel: "आयु",
                genderLabel: "लिंग",
                questionSuggestionLabel: "प्रश्न सुझाव",
                suggestedTypeLabel: "सुझाया गया प्रकार",
                suggestedOptionsLabel: "सुझाए गए विकल्प",
                locked: "लॉक किया गया",
                thisWeek: "इस सप्ताह",
                weekOf: "सप्ताह",
                autoLang: "ऑटो",
                submit: "उत्तर भेजें",
                privacy: "गुमनाम। सुरक्षित।",
                resultsTitle: "सामूहिक आवाज",
                resultsSubtitle: "देखें कि आप समुदाय के बीच कहां खड़े हैं।",
                countdown: "खुलासा में",
                endsAt: "समाप्त",
                low: "कम",
                high: "ज्यादा",
                responsePlaceholder: "अपने मन की बात कहें...",
                countryPlaceholder: "देश (वैकल्पिक)",
                cityPlaceholder: "शहर (वैकल्पिक)",
                agePlaceholder: "आयु (वैकल्पिक)",
                genderPlaceholder: "लिंग (वैकल्पिक)",
                unlockGate: "सामुदायिक अंतर्दृष्टि अनलॉक करें।",
                voicesHeard: "आवाजें सुनी गईं",
                topInsight: "मुख्य अंतर्दृष्टि",
                whereYouFit: "आप कहां फिट होते हैं",
                alreadyAnswered: "आपने अपनी आवाज जोड़ दी है।",
                seeCompare: "तुलना देखें ↓",
                footer1: "हर सप्ताह एक प्रश्न। अगले बुधवार को मिलते हैं।",
                footer2: "एक प्रश्न। एक आदर्श वाक्य। एक पृथ्वी।",
                demographics: "वैकल्पिक जनसांख्यिकी",
                demographicsNote: "केवल कुल गणना दिखाई गई है।",
                topCountries: "शीर्ष देश",
                topCities: "शीर्ष शहर",
                gender: "लिंग",
                age: "आयु",
                suggestTitle: "आपका प्रश्न",
                suggestNote: "कोई नाम नहीं।",
                suggestBtn: "विचार भेजें",
                suggestPlaceholder: "आप कौन सा प्रश्न पूछना चाहेंगे?",
                suggestType: "प्रकार (वैकल्पिक)",
                typeFree: "मुक्त पाठ",
                typeMC: "बहुविकल्पी",
                typeScale: "पैमाना (1-5)",
                suggestOptions: "उत्तर विकल्प (वैकल्पिक)",
                enterCountry: "देश दर्ज करें",
                enterCity: "शहर दर्ज करें",
                pleaseSelect: "कृपया चयन करें।",
                pleaseChooseRating: "कृपया रेटिंग चुनें।",
                submissionFailed: "विफल",
                networkError: "नेटवर्क त्रुटि",
                writeMore: "थोड़ा और लिखें।",
                ideaFailed: "विचार नहीं भेजा जा सका।",
                ideaReceived: "विचार प्राप्त हुआ। धन्यवाद।",
                notEnoughData: "पर्याप्त डेटा नहीं",
                noMatches: "कोई मेल नहीं",
                keepTypingHint: "टाइप करते रहें...",
                majority: "आप बहुमत के साथ हैं",
                minority: "आप अल्पसंख्यक में हैं",
                alignMost: "आप सबसे अधिक संरेखित करते हैं",
                thanks: "भाग लेने के लिए धन्यवाद।",
				lndTitle: "एक प्रश्न",
                lnd1: "शोर की दुनिया में, हम संकेत तलाशते हैं।",
                lnd2: "हर बुधवार, एक नया सवाल।",
                lnd3: "आपका उत्तर गुमनाम है। अंतर्दृष्टि सामूहिक है।",
                lndBtn: "सामूहिक में शामिल हों"
            },
			ar: {
				appTitle: "سؤال واحد",
                lndTitle: "سؤال واحد",
                lnd1: "في عالم من الضوضاء، نبحث عن إشارة.",
                lnd2: "كل يوم أربعاء، سؤال جديد.",
                lnd3: "إجابتك مجهولة. الرؤية جماعية.",
                lndBtn: "انضم إلى المجموعة",
				language: "اللغة",
				installApp: "تثبيت التطبيق",
				toggleMode: "فاتح/داكن",
				toggleTheme: "السمة",
				yourResponseLabel: "إجابتك",
				countryLabel: "الدولة",
				cityLabel: "المدينة",
				ageLabel: "العمر",
				genderLabel: "النوع",
				questionSuggestionLabel: "اقتراح سؤال",
				suggestedTypeLabel: "النوع المقترح",
				suggestedOptionsLabel: "الخيارات المقترحة",
				locked: "مغلق",
				thisWeek: "هذا الأسبوع",
				weekOf: "أسبوع",
				autoLang: "تلقائي",
				submit: "إرسال الإجابة",
				privacy: "مجهول. مجمّع. آمن.",
				resultsTitle: "الصوت الجماعي",
				resultsSubtitle: "هنا مكانك بين المجتمع.",
				countdown: "يُكشف خلال",
				endsAt: "ينتهي",
				low: "منخفض",
				high: "مرتفع",
				responsePlaceholder: "قل ما في بالك...",
				countryPlaceholder: "الدولة (اختياري)",
				cityPlaceholder: "المدينة (اختياري)",
				agePlaceholder: "العمر (اختياري)",
				genderPlaceholder: "النوع (اختياري)",
				unlockGate: "افتح رؤى المجتمع عبر مشاركة إجابتك الصادقة أولاً.",
				voicesHeard: "عدد المشاركات",
				topInsight: "أبرز فكرة",
				whereYouFit: "مكانك",
				alreadyAnswered: "لقد أضفت صوتك إلى الجماعة.",
				seeCompare: "شاهد المقارنة ↓",
				footer1: "سؤال واحد كل أسبوع. نراك الأربعاء القادم.",
				footer2: "سؤال واحد. شعار واحد. أرض واحدة.",
				demographics: "بيانات اختيارية",
				demographicsNote: "يتم عرض المجاميع فقط.",
				topCountries: "أكثر الدول",
				topCities: "أكثر المدن",
				gender: "النوع",
				age: "العمر",
				suggestTitle: "سؤالك",
				suggestNote:
					"بدون أسماء مستخدمين. إذا تم اختيار فكرتك فلن يتم تحديد هويتك.",
				suggestBtn: "إرسال الفكرة",
				suggestPlaceholder: "ما هو السؤال الواحد الذي تريد أن يجيب عنه الجميع؟",
				suggestType: "النوع (اختياري)",
				typeFree: "نص حر",
				typeMC: "اختيار من متعدد",
				typeScale: "مقياس (1–5)",
				suggestOptions: "خيارات الإجابة (اختياري)",
				enterCountry: "أدخل دولتك",
				enterCity: "أدخل مدينتك",
				pleaseSelect: "يرجى اختيار خيار.",
				pleaseChooseRating: "يرجى اختيار تقييم.",
				submissionFailed: "فشل الإرسال",
				networkError: "خطأ في الشبكة",
				writeMore: "اكتب أكثر قليلاً حتى نفهم.",
				ideaFailed: "تعذر إرسال فكرتك.",
				ideaReceived: "تم استلام الفكرة. شكراً لك.",
				notEnoughData: "لا توجد بيانات كافية بعد",
				noMatches: "لا نتائج",
				keepTypingHint: "تابع الكتابة لاستخدام قيمة مخصصة",
				majority: "أنت مع الأغلبية",
				minority: "أنت ضمن الأقلية",
				alignMost: "أقرب ما تكون إلى",
				thanks: "شكراً لإضافة صوتك.",
			},
			ur: {
				appTitle: "ایک سوال",
				language: "زبان",
				installApp: "ایپ انسٹال کریں",
				toggleMode: "لائٹ/ڈارک",
				toggleTheme: "تھیم",
				yourResponseLabel: "آپ کا جواب",
				countryLabel: "ملک",
				cityLabel: "شہر",
				ageLabel: "عمر",
				genderLabel: "جنس",
				questionSuggestionLabel: "سوال کی تجویز",
				suggestedTypeLabel: "تجویز کردہ قسم",
				suggestedOptionsLabel: "تجویز کردہ اختیارات",
				locked: "لاک",
				thisWeek: "اس ہفتے",
				weekOf: "ہفتہ (سے)",
				autoLang: "خودکار",
				submit: "جواب جمع کریں",
				privacy: "گمنام۔ مجموعی۔ محفوظ۔",
				resultsTitle: "اجتماعی آواز",
				resultsSubtitle: "یہاں آپ کی جگہ کمیونٹی میں ہے۔",
				countdown: "کھلنے میں",
				endsAt: "اختتام",
				low: "کم",
				high: "زیادہ",
				responsePlaceholder: "اپنی بات کہیں...",
				countryPlaceholder: "ملک (اختیاری)",
				cityPlaceholder: "شہر (اختیاری)",
				agePlaceholder: "عمر (اختیاری)",
				genderPlaceholder: "جنس (اختیاری)",
				unlockGate: "نتائج دیکھنے کے لیے پہلے اپنا سچا جواب دیں۔",
				voicesHeard: "جوابات کی تعداد",
				topInsight: "اہم نکتہ",
				whereYouFit: "آپ کہاں آتے ہیں",
				alreadyAnswered: "آپ نے اپنی آواز شامل کر دی ہے۔",
				seeCompare: "موازنہ دیکھیں ↓",
				footer1: "ہر ہفتے ایک سوال۔ اگلے بدھ کو ملتے ہیں۔",
				footer2: "ایک سوال۔ ایک نعرہ۔ ایک زمین۔",
				demographics: "اختیاری معلومات",
				demographicsNote: "صرف مجموعی اعداد دکھائے جاتے ہیں۔",
				topCountries: "نمایاں ممالک",
				topCities: "نمایاں شہر",
				gender: "جنس",
				age: "عمر",
				suggestTitle: "آپ کا سوال",
				suggestNote:
					"کوئی صارف نام نہیں۔ اگر آپ کا خیال منتخب ہوا تو شناخت ظاہر نہیں ہوگی۔",
				suggestBtn: "خیال بھیجیں",
				suggestPlaceholder: "وہ کون سا ایک سوال ہے جس کا جواب سب دیں؟",
				suggestType: "قسم (اختیاری)",
				typeFree: "آزاد متن",
				typeMC: "کثیر انتخاب",
				typeScale: "اسکیل (1–5)",
				suggestOptions: "جواب کے اختیارات (اختیاری)",
				enterCountry: "اپنا ملک درج کریں",
				enterCity: "اپنا شہر درج کریں",
				pleaseSelect: "براہ کرم ایک انتخاب کریں۔",
				pleaseChooseRating: "براہ کرم درجہ بندی منتخب کریں۔",
				submissionFailed: "جمع کرنے میں ناکامی",
				networkError: "نیٹ ورک کی خرابی",
				writeMore: "براہ کرم تھوڑا مزید لکھیں تاکہ سمجھ آ سکے۔",
				ideaFailed: "آپ کا خیال نہیں بھیجا جا سکا۔",
				ideaReceived: "خیال موصول ہوا۔ شکریہ۔",
				notEnoughData: "ابھی کافی ڈیٹا نہیں",
				noMatches: "کوئی نتیجہ نہیں",
				keepTypingHint: "اپنی مرضی کی قدر کے لیے لکھتے رہیں",
				majority: "آپ اکثریت کے ساتھ ہیں",
				minority: "آپ اقلیت میں ہیں",
				alignMost: "آپ سب سے زیادہ اس کے ساتھ ہیں",
				thanks: "آپ کی آواز شامل کرنے کا شکریہ۔",
			},
			hi: {
				appTitle: "एक प्रश्न",
				language: "भाषा",
				installApp: "ऐप इंस्टॉल करें",
				toggleMode: "लाइट/डार्क",
				toggleTheme: "थीम",
				yourResponseLabel: "आपका उत्तर",
				countryLabel: "देश",
				cityLabel: "शहर",
				ageLabel: "आयु",
				genderLabel: "लिंग",
				questionSuggestionLabel: "प्रश्न सुझाव",
				suggestedTypeLabel: "सुझाया प्रकार",
				suggestedOptionsLabel: "सुझाए विकल्प",
				locked: "लॉक",
				thisWeek: "इस सप्ताह",
				weekOf: "सप्ताह (से)",
				autoLang: "ऑटो",
				submit: "उत्तर भेजें",
				privacy: "गुमनाम। समेकित। सुरक्षित।",
				resultsTitle: "सामूहिक आवाज़",
				resultsSubtitle: "यहाँ आप समुदाय में कहाँ खड़े हैं।",
				countdown: "खुलेगा",
				endsAt: "समाप्त",
				low: "कम",
				high: "अधिक",
				responsePlaceholder: "अपनी बात कहें...",
				countryPlaceholder: "देश (वैकल्पिक)",
				cityPlaceholder: "शहर (वैकल्पिक)",
				agePlaceholder: "आयु (वैकल्पिक)",
				genderPlaceholder: "लिंग (वैकल्पिक)",
				unlockGate:
					"समुदाय की जानकारी देखने के लिए पहले अपना ईमानदार उत्तर साझा करें।",
				voicesHeard: "कुल प्रतिक्रियाएँ",
				topInsight: "शीर्ष इनसाइट",
				whereYouFit: "आप कहाँ फिट होते हैं",
				alreadyAnswered: "आपने अपनी आवाज़ जोड़ दी है।",
				seeCompare: "तुलना देखें ↓",
				footer1: "हर सप्ताह एक प्रश्न। अगले बुधवार मिलते हैं।",
				footer2: "एक प्रश्न। एक आदर्श वाक्य। एक पृथ्वी।",
				demographics: "वैकल्पिक जनसांख्यिकी",
				demographicsNote: "केवल समेकित आँकड़े दिखाए जाते हैं।",
				topCountries: "शीर्ष देश",
				topCities: "शीर्ष शहर",
				gender: "लिंग",
				age: "आयु",
				suggestTitle: "आपका प्रश्न",
				suggestNote:
					"कोई यूज़रनेम नहीं। यदि आपका विचार चुना गया, तो पहचान नहीं होगी।",
				suggestBtn: "विचार भेजें",
				suggestPlaceholder:
					"वह कौन-सा एक प्रश्न है जिसका उत्तर आप सब से चाहते हैं?",
				suggestType: "प्रकार (वैकल्पिक)",
				typeFree: "मुक्त पाठ",
				typeMC: "बहुविकल्पी",
				typeScale: "स्केल (1–5)",
				suggestOptions: "उत्तर विकल्प (वैकल्पिक)",
				enterCountry: "अपना देश लिखें",
				enterCity: "अपना शहर लिखें",
				pleaseSelect: "कृपया चयन करें।",
				pleaseChooseRating: "कृपया रेटिंग चुनें।",
				submissionFailed: "भेजना विफल",
				networkError: "नेटवर्क त्रुटि",
				writeMore: "थोड़ा और लिखें ताकि हम समझ सकें।",
				ideaFailed: "आपका विचार भेजा नहीं जा सका।",
				ideaReceived: "विचार मिला। धन्यवाद।",
				notEnoughData: "अभी पर्याप्त डेटा नहीं",
				noMatches: "कोई मिलान नहीं",
				keepTypingHint: "कस्टम मान के लिए टाइप करते रहें",
				majority: "आप बहुमत में हैं",
				minority: "आप अल्पसंख्यक में हैं",
				alignMost: "आप सबसे अधिक मेल खाते हैं",
				thanks: "अपनी आवाज़ जोड़ने के लिए धन्यवाद।",
			},
			zh: {
				appTitle: "一问",
				language: "语言",
				installApp: "安装应用",
				toggleMode: "明/暗",
				toggleTheme: "主题",
				yourResponseLabel: "你的回答",
				countryLabel: "国家",
				cityLabel: "城市",
				ageLabel: "年龄",
				genderLabel: "性别",
				questionSuggestionLabel: "问题建议",
				suggestedTypeLabel: "建议类型",
				suggestedOptionsLabel: "建议选项",
				locked: "已锁定",
				thisWeek: "本周",
				weekOf: "周（从）",
				autoLang: "自动",
				submit: "提交回答",
				privacy: "匿名。汇总。安全。",
				resultsTitle: "集体声音",
				resultsSubtitle: "看看你在社区中的位置。",
				countdown: "解锁倒计时",
				endsAt: "结束",
				low: "低",
				high: "高",
				responsePlaceholder: "说出你的想法...",
				countryPlaceholder: "国家（可选）",
				cityPlaceholder: "城市（可选）",
				agePlaceholder: "年龄（可选）",
				genderPlaceholder: "性别（可选）",
				unlockGate: "先提交你的真实回答，才能解锁社区洞察。",
				voicesHeard: "参与人数",
				topInsight: "最佳洞察",
				whereYouFit: "你的位置",
				alreadyAnswered: "你已经加入了集体声音。",
				seeCompare: "查看对比 ↓",
				footer1: "每周一问。下周三见。",
				footer2: "一问。一句格言。一颗地球。",
				demographics: "可选人口信息",
				demographicsNote: "仅显示汇总统计。",
				topCountries: "热门国家",
				topCities: "热门城市",
				gender: "性别",
				age: "年龄",
				suggestTitle: "你的问题",
				suggestNote: "无用户名。若你的想法被选中，也不会被识别。",
				suggestBtn: "发送想法",
				suggestPlaceholder: "你希望大家都回答的一个问题是什么？",
				suggestType: "类型（可选）",
				typeFree: "自由文本",
				typeMC: "多选题",
				typeScale: "量表（1–5）",
				suggestOptions: "答案选项（可选）",
				enterCountry: "输入你的国家",
				enterCity: "输入你的城市",
				pleaseSelect: "请选择一个选项。",
				pleaseChooseRating: "请选择一个评分。",
				submissionFailed: "提交失败",
				networkError: "网络错误",
				writeMore: "再写一点，让我们更好理解。",
				ideaFailed: "无法发送你的想法。",
				ideaReceived: "已收到想法。谢谢。",
				notEnoughData: "数据还不够",
				noMatches: "没有匹配项",
				keepTypingHint: "继续输入以使用自定义值",
				majority: "你属于多数",
				minority: "你属于少数",
				alignMost: "你最接近",
				thanks: "感谢你加入集体声音。",
			},
			ja: {
				appTitle: "ひとつの質問",
				language: "言語",
				installApp: "アプリをインストール",
				toggleMode: "ライト/ダーク",
				toggleTheme: "テーマ",
				yourResponseLabel: "あなたの回答",
				countryLabel: "国",
				cityLabel: "都市",
				ageLabel: "年齢",
				genderLabel: "性別",
				questionSuggestionLabel: "質問の提案",
				suggestedTypeLabel: "提案タイプ",
				suggestedOptionsLabel: "提案オプション",
				locked: "ロック中",
				thisWeek: "今週",
				weekOf: "週（開始）",
				autoLang: "自動",
				submit: "回答を送信",
				privacy: "匿名。集計。安全。",
				resultsTitle: "みんなの声",
				resultsSubtitle: "コミュニティの中でのあなたの位置です。",
				countdown: "公開まで",
				endsAt: "終了",
				low: "低",
				high: "高",
				responsePlaceholder: "正直に書いてください...",
				countryPlaceholder: "国（任意）",
				cityPlaceholder: "都市（任意）",
				agePlaceholder: "年齢（任意）",
				genderPlaceholder: "性別（任意）",
				unlockGate:
					"先に正直な回答を送信して、コミュニティの洞察を解放しましょう。",
				voicesHeard: "参加人数",
				topInsight: "トップインサイト",
				whereYouFit: "あなたの立ち位置",
				alreadyAnswered: "あなたの声を追加しました。",
				seeCompare: "比較を見る ↓",
				footer1: "週にひとつの質問。次の水曜日に。",
				footer2: "ひとつの質問。ひとつのモットー。ひとつの地球。",
				demographics: "任意の属性",
				demographicsNote: "表示は集計のみです。",
				topCountries: "上位の国",
				topCities: "上位の都市",
				gender: "性別",
				age: "年齢",
				suggestTitle: "あなたの質問",
				suggestNote: "ユーザー名なし。採用されても特定されません。",
				suggestBtn: "送信",
				suggestPlaceholder: "みんなに答えてほしい「ひとつの質問」は？",
				suggestType: "タイプ（任意）",
				typeFree: "自由記述",
				typeMC: "複数選択",
				typeScale: "スケール（1–5）",
				suggestOptions: "回答の選択肢（任意）",
				enterCountry: "国を入力してください",
				enterCity: "都市を入力してください",
				pleaseSelect: "選択してください。",
				pleaseChooseRating: "評価を選んでください。",
				submissionFailed: "送信に失敗しました",
				networkError: "ネットワークエラー",
				writeMore: "もう少し書いてください。",
				ideaFailed: "アイデアを送信できませんでした。",
				ideaReceived: "受け取りました。ありがとうございます。",
				notEnoughData: "まだ十分なデータがありません",
				noMatches: "一致するものがありません",
				keepTypingHint: "カスタム値を使うには入力を続けてください",
				majority: "多数派です",
				minority: "少数派です",
				alignMost: "最も近いのは",
				thanks: "声を追加してくれてありがとう。",
			},
		};

		const select = document.getElementById("language-select");
		if (!select) return;

		const langs = [
			{ code: "", label: "Auto" },
			{ code: "en", label: "English" },
			{ code: "es", label: "Español" },
			{ code: "fr", label: "Français" },
			{ code: "de", label: "Deutsch" },
			{ code: "ar", label: "العربية" },
			{ code: "ur", label: "اردو" },
			{ code: "hi", label: "हिन्दी" },
			{ code: "zh", label: "中文" },
			{ code: "ja", label: "日本語" },
		];

		select.innerHTML = "";
		langs.forEach((l) => {
			const opt = document.createElement("option");
			opt.value = l.code;
			opt.textContent = l.label;
			select.appendChild(opt);
		});

		if (this.state.lang) select.value = this.state.lang;
		this.applyI18n();
	},

	applyI18n() {
		const lang = this.state.lang || (navigator.language || "en").slice(0, 2);
		const dict = this.i18n[lang] || {};
		const en = this.i18n.en || {};
		const t = (key) => dict[key] || en[key] || "";

		document.querySelectorAll("[data-i18n]").forEach((el) => {
			const key = el.getAttribute("data-i18n");
			const val = t(key);
			if (val) el.textContent = val;
		});

		document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
			const key = el.getAttribute("data-i18n-placeholder");
			const val = t(key);
			if (val) el.setAttribute("placeholder", val);
		});

		document.querySelectorAll("[data-i18n-aria-label]").forEach((el) => {
			const key = el.getAttribute("data-i18n-aria-label");
			const val = t(key);
			if (val) el.setAttribute("aria-label", val);
		});

		// Keep document title in sync with current language.
		const title = t("appTitle");
		if (title) document.title = title;

		// Localize the "Auto" language option label.
		const langSelect = document.getElementById("language-select");
		if (langSelect && langSelect.options && langSelect.options.length) {
			const autoLabel = t("autoLang");
			if (autoLabel) langSelect.options[0].textContent = autoLabel;
		}

		document.documentElement.setAttribute("lang", lang === "" ? "en" : lang);

		if (lang === "ar" || lang === "ur") {
			document.documentElement.setAttribute("dir", "rtl");
		} else {
			document.documentElement.setAttribute("dir", "ltr");
		}

		this._t = t;
	},

	initGeoLists() {
		this.geo = {
			countries: [],
			citiesByCountry: {},
		};

        // Load exhaustive list
        fetch("/static/countries.json")
            .then(r => r.json())
            .then(data => {
                this.geo.citiesByCountry = data;
                this.geo.countries = Object.keys(data).sort();
            })
            .catch(() => {
                // Fallback or silent fail
                console.warn("Could not load geo data.");
            });

		this.combos = {};

		this.setupCombobox(
			"country-input",
			"country-listbox",
			() => [...this.geo.countries, "Other"],
			(val) => {
				this.updateCityList(val);
			},
		);

		this.setupCombobox("city-input", "city-listbox", () =>
			this.getCityOptions(),
		);

		this.setupCombobox("gender-input", "gender-listbox", () => [
			"Woman",
			"Man",
			"Non-binary",
			"Prefer not to say",
			"Other",
		]);

		const presetCountry = document.getElementById("country-input")?.value || "";
		this.updateCityList(presetCountry);
	},

	getCityOptions() {
		const country = document.getElementById("country-input")?.value || "";
		const trimmed = (country || "").trim();
		const cities = this.geo?.citiesByCountry?.[trimmed] || [];
		return [...cities, "Other"];
	},

	updateCityList(country) {
		const combo = this.combos?.city;
		if (combo) {
			combo.options = this.getCityOptions();
			this.renderCombobox(combo);
		}
	},

	setupCombobox(inputId, listId, getOptions, onPick) {
		const input = document.getElementById(inputId);
		const list = document.getElementById(listId);
		if (!input || !list) return;

		const name = inputId.replace("-input", "");
		const combo = {
			name,
			input,
			list,
			getOptions,
			options: getOptions(),
			activeIndex: -1,
			open: false,
		};

		this.combos[name] = combo;

		const close = () => {
			combo.open = false;
			combo.activeIndex = -1;
			combo.list.classList.add("hidden");
			combo.input.setAttribute("aria-expanded", "false");
		};

		const open = () => {
			combo.open = true;
			combo.options = combo.getOptions();
			this.renderCombobox(combo);
			combo.list.classList.remove("hidden");
			combo.input.setAttribute("aria-expanded", "true");
		};

		input.addEventListener("focus", () => open());
		input.addEventListener("click", () => open());

		input.addEventListener("input", () => {
			if (!combo.open) open();
			this.renderCombobox(combo);
			if (combo.name === "country") {
				this.updateCityList(combo.input.value);
			}
		});

		input.addEventListener("keydown", (e) => {
			if (!combo.open && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
				open();
				e.preventDefault();
				return;
			}

			const items = combo.list.querySelectorAll(".combo-item");
			if (!items.length) return;

			if (e.key === "ArrowDown") {
				combo.activeIndex = Math.min(combo.activeIndex + 1, items.length - 1);
				this.syncComboActive(combo);
				e.preventDefault();
			} else if (e.key === "ArrowUp") {
				combo.activeIndex = Math.max(combo.activeIndex - 1, 0);
				this.syncComboActive(combo);
				e.preventDefault();
			} else if (e.key === "Enter") {
				if (combo.activeIndex >= 0 && items[combo.activeIndex]) {
					items[combo.activeIndex].click();
					e.preventDefault();
				}
			} else if (e.key === "Escape") {
				close();
			}
		});

		document.addEventListener("click", (e) => {
			if (combo.list.contains(e.target) || combo.input.contains(e.target))
				return;
			close();
		});

		this.renderCombobox(combo);

		combo.onPick = (val) => {
			if (onPick) onPick(val);
			close();
		};
	},

	syncComboActive(combo) {
		const items = combo.list.querySelectorAll(".combo-item");
		items.forEach((it, idx) =>
			it.classList.toggle("active", idx === combo.activeIndex),
		);
		const active = items[combo.activeIndex];
		if (active) active.scrollIntoView({ block: "nearest" });
	},

	renderCombobox(combo) {
		const q = (combo.input.value || "").trim().toLowerCase();
		const options = (combo.options || [])
			.filter((o) => {
				if (!q) return true;
				return (o || "").toLowerCase().includes(q);
			})
			.slice(0, 20);

		combo.list.innerHTML = "";

		if (!options.length) {
			const empty = document.createElement("div");
			empty.className = "combo-item";
			const t = this._t || ((k) => k);
			empty.innerHTML = `<span>${escapeHtml(
				t("noMatches"),
			)}</span><span class="combo-muted">${escapeHtml(
				t("keepTypingHint"),
			)}</span>`;
			empty.addEventListener("mousedown", (e) => e.preventDefault());
			combo.list.appendChild(empty);
			combo.activeIndex = -1;
			return;
		}

		options.forEach((opt, idx) => {
			const row = document.createElement("div");
			row.className = "combo-item";
			row.setAttribute("role", "option");
			row.textContent = opt;
			row.addEventListener("mousedown", (e) => e.preventDefault());
			row.addEventListener("click", () => {
				let chosen = opt;
				if (opt === "Other") {
					const msgKey =
						combo.name === "country"
							? "enterCountry"
							: combo.name === "city"
								? "enterCity"
								: "enterCity";
					const msg = this._t ? this._t(msgKey) : msgKey;
					const entered = (window.prompt(msg) || "").trim();
					if (!entered) return;
					chosen = entered;
				}
				combo.input.value = chosen;
				if (combo.onPick) combo.onPick(chosen);
			});
			combo.list.appendChild(row);
			if (idx === combo.activeIndex) row.classList.add("active");
		});
	},

	async loadData() {
        const lang = this.state.lang || "en";
		try {
			const res = await fetch(`/api/home?lang=${lang}`);
			const data = await res.json();


			document.getElementById("loader").classList.add("hidden");

			if (data.current) {
				this.renderCurrentWeek(data.current);
				if (data.current.expires_at) {
					this.startCountdown(data.current.expires_at);
				}
			}
		} catch (err) {
			console.error(err);
		}
	},

	renderCurrentWeek(data) {
		const t = this._t || ((k) => k);
		const badge = document.getElementById("week-badge");
		if (badge) {
			if (data.week_start_date) {
				try {
					const d = new Date(`${data.week_start_date}T00:00:00`);
					const fmt = new Intl.DateTimeFormat(undefined, {
						year: "numeric",
						month: "short",
						day: "2-digit",
					});
					badge.textContent = `${t("weekOf")} ${fmt.format(d)}`;
				} catch {
					badge.textContent = data.week_label || t("thisWeek");
				}
			} else {
				badge.textContent = data.week_label || t("thisWeek");
			}
		}
		if (data.is_locked) {
			document.getElementById("lock-status").classList.remove("hidden");
		}

		this.animateQuestion(
			document.getElementById("question-text"),
			data.question_text,
		);

		this.state.qType = data.question_type;
		this.state.userHasAnswered = data.can_view_results;

		this.renderInputs(data);

		if (this.state.userHasAnswered) {
			this.showPostSubmitState();
		}
	},

	renderInputs(data) {
		const type = data.question_type;
		const form = document.getElementById("response-form");
		const freeText = document.getElementById("free-text-wrap");
		const mcWrap = document.getElementById("mc-wrap");
		const scaleWrap = document.getElementById("scale-wrap");

		freeText.classList.add("hidden");
		mcWrap.classList.add("hidden");
		scaleWrap.classList.add("hidden");

		if (type === "multiple_choice") {
			mcWrap.classList.remove("hidden");
			const container = document.getElementById("mc-options");
			container.innerHTML = "";
			data.options.forEach((opt) => {
				const btn = document.createElement("button");
				btn.className = "choice-btn";
				btn.type = "button";
				btn.textContent = opt.text;
				btn.onclick = () => {
					document
						.querySelectorAll(".choice-btn")
						.forEach((b) => b.classList.remove("selected"));
					btn.classList.add("selected");
					this.state.selectedOption = opt.id;
				};
				container.appendChild(btn);
			});
		} else if (type === "scale_1_5") {
			scaleWrap.classList.remove("hidden");
			document.querySelectorAll(".scale-btn").forEach((btn) => {
				btn.onclick = () => {
					document
						.querySelectorAll(".scale-btn")
						.forEach((b) => b.classList.remove("selected"));
					btn.classList.add("selected");
					this.state.selectedOption = btn.dataset.scale;
				};
			});
		} else {
			freeText.classList.remove("hidden");
		}

		if (!data.can_view_results && !data.is_locked) {
			form.classList.remove("hidden");
		}
	},

	animateQuestion(element, text) {
		if (!element) return;

		// Render words as no-wrap containers so the browser never breaks inside a word.
		element.innerHTML = "";
		const parts = String(text || "").split(/(\s+)/);
		parts.forEach((part) => {
			if (!part) return;
			if (/^\s+$/.test(part)) {
				element.appendChild(document.createTextNode(part));
				return;
			}

			const word = document.createElement("span");
			word.className = "q-word";
			for (const ch of part) {
				const span = document.createElement("span");
				span.className = "q-char";
				span.textContent = ch;
				word.appendChild(span);
			}
			element.appendChild(word);
		});

		if (window.anime) {
			window.anime.timeline({ loop: false }).add({
				targets: element.querySelectorAll(".q-char"),
				opacity: [0, 1],
				translateY: [10, 0],
				delay: window.anime.stagger(12),
				duration: 520,
				easing: "easeOutQuad",
			});
		}
	},

	startCountdown(expiryStr) {
		const iso = expiryStr.replace(" ", "T");
		const target = new Date(iso).getTime();
		const el = document.getElementById("countdown-timer");
		const elWrap = document.getElementById("countdown-wrap");
		const meta = document.getElementById("countdown-meta");

		if (isNaN(target)) return;

		elWrap.classList.remove("hidden");

		if (meta) {
			const t = this._t || ((k) => k);
			const dt = new Date(target);
			const fmt = new Intl.DateTimeFormat(undefined, {
				weekday: "short",
				year: "numeric",
				month: "short",
				day: "2-digit",
				hour: "2-digit",
				minute: "2-digit",
				timeZoneName: "short",
			});
			meta.textContent = `${t("endsAt")}: ${fmt.format(dt)}`;
		}

		const update = () => {
			const now = new Date().getTime();
			const dist = target - now;

			if (dist < 0) {
				el.textContent = "ENDED";
				return;
			}

			if (window.moment) {
				const dur = window.moment.duration(dist);
				const days = Math.floor(dur.asDays());
				const hh = String(dur.hours()).padStart(2, "0");
				const mm = String(dur.minutes()).padStart(2, "0");
				const ss = String(dur.seconds()).padStart(2, "0");
				el.textContent =
					days > 0 ? `${days}d ${hh}:${mm}:${ss}` : `${hh}:${mm}:${ss}`;
			} else {
				const d = Math.floor(dist / (1000 * 60 * 60 * 24));
				const h = Math.floor((dist % (1000 * 60 * 60 * 24)) / (1000 * 60 * 60));
				const m = Math.floor((dist % (1000 * 60 * 60)) / (1000 * 60));
				const s = Math.floor((dist % (1000 * 60)) / 1000);
				let text = "";
				if (d > 0) text += `${d}d `;
				text += `${h}h ${m}m ${s}s`;
				el.textContent = text;
			}
		};

		update();
		setInterval(update, 1000);
	},

	async submitResponse() {
		const btn = document.getElementById("submit-btn");
		const status = document.getElementById("submit-status");

		const country =
			document.getElementById("country-input")?.value.trim() || "";
		const city = document.getElementById("city-input")?.value.trim() || "";
		const age = document.getElementById("age-input")?.value;
		const gender = document.getElementById("gender-input")?.value.trim() || "";

		const payload = {
			response_text: null,
			option_id: null,
			scale_value: null,
			country: country || null,
			city: city || null,
			age: age === "" || age === undefined ? null : age,
			gender: gender || null,
		};

		if (this.state.qType === "free_text") {
			const txt = document.getElementById("response-input").value.trim();
			if (!txt) return;
			payload.response_text = txt;
		} else if (this.state.qType === "multiple_choice") {
			if (!this.state.selectedOption) {
				status.textContent = this._t
					? this._t("pleaseSelect")
					: "Please make a selection.";
				status.classList.add("error");
				return;
			}
			payload.option_id = this.state.selectedOption;
		} else if (this.state.qType === "scale_1_5") {
			if (!this.state.selectedOption) {
				status.textContent = this._t
					? this._t("pleaseChooseRating")
					: "Please choose a rating.";
				status.classList.add("error");
				return;
			}
			payload.scale_value = this.state.selectedOption;
		}

		btn.classList.add("loading");
		btn.disabled = true;
		status.textContent = "";

		try {
			const res = await fetch("/api/responses", {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify(payload),
			});
			const data = await res.json();

			if (res.ok) {
				this.state.userHasAnswered = true;
				this.state.whereYouStand = data.where_you_stand || null;
				this.showPostSubmitState();
			} else {
				status.textContent =
					data.error ||
					(this._t ? this._t("submissionFailed") : "Submission failed");
				status.classList.add("error");
				btn.disabled = false;
				btn.classList.remove("loading");
			}
		} catch (err) {
			status.textContent = this._t ? this._t("networkError") : "Network error";
			status.classList.add("error");
			btn.disabled = false;
		}
	},

	showPostSubmitState() {
		document.getElementById("response-form").classList.add("hidden");
		document.getElementById("already-answered-all").classList.remove("hidden");

		const results = document.getElementById("results-section");
		results.classList.remove("hidden");
		results.classList.add("visible");

		if (window.anime) {
			window.anime({
				targets: results,
				opacity: [0, 1],
				translateY: [14, 0],
				duration: 650,
				easing: "easeOutCubic",
			});
		}

		this.fetchResults();
	},

	async fetchResults() {
		const res = await fetch("/api/results/current");
		if (!res.ok) {
			document.getElementById("results-gate").classList.remove("hidden");
			const gate = document.getElementById("results-gate");
			if (gate && window.anime) {
				window.anime({
					targets: gate,
					opacity: [0, 1],
					duration: 360,
					easing: "linear",
				});
			}
			return;
		}

		const data = await res.json();
		const gate = document.getElementById("results-gate");
		if (gate) gate.classList.add("hidden");

		document.getElementById("total-responses").textContent =
			data.total_responses;

		if (data.top_insights && data.top_insights.length > 0) {
			document.getElementById("top-insight").textContent =
				`"${data.top_insights[0]}"`;
		}

		this.renderCharts(data.theme_rows);

		if (this.state.whereYouStand) {
			const wrap = document.getElementById("user-stand-wrap");
			const text = document.getElementById("user-match-text");
			if (wrap && text) {
				wrap.classList.remove("hidden");
				const w = this.state.whereYouStand;
				const t = this._t || ((k) => k);
				if (w.majority_position === true) {
					text.textContent = `${t("majority")}${
						w.matched_label ? ` ("${w.matched_label}")` : ""
					}.`;
				} else if (w.majority_position === false) {
					text.textContent = `${t("minority")}${
						w.matched_label ? ` ("${w.matched_label}")` : ""
					}.`;
				} else if (w.matched_label) {
					text.textContent = `${t("alignMost")}: "${w.matched_label}".`;
				} else {
					text.textContent = t("thanks");
				}
			}
		}

		if (data.demographics) {
			this.renderDemographics(data.demographics);
		}
	},

	renderDemographics(demo) {
		const wrap = document.getElementById("demo-wrap");
		if (!wrap) return;

		const t = this._t || ((k) => k);

		const setList = (id, rows) => {
			const el = document.getElementById(id);
			if (!el) return;
			el.innerHTML = "";
			if (!rows || rows.length === 0) {
				const span = document.createElement("span");
				span.className = "pill";
				span.textContent = t("notEnoughData");
				el.appendChild(span);
				return;
			}
			rows.forEach((r) => {
				const pill = document.createElement("span");
				pill.className = "pill";
				pill.innerHTML = `${r.label} <strong>${Math.round(
					r.percent,
				)}%</strong>`;
				el.appendChild(pill);
			});
		};

		setList("demo-countries", demo.countries);
		setList("demo-cities", demo.cities);
		setList("demo-gender", demo.gender);
		setList("demo-age", demo.age_buckets);

		wrap.classList.remove("hidden");
	},

	async submitSuggestion() {
		const status = document.getElementById("suggest-status");
		const text = document.getElementById("suggest-text")?.value.trim() || "";
		const type = document.getElementById("suggest-type")?.value || "";
		const options =
			document.getElementById("suggest-options")?.value.trim() || "";

		status.textContent = "";
		status.classList.remove("error", "success");

		if (text.length < 8) {
			status.textContent = this._t
				? this._t("writeMore")
				: "Write a bit more so we can understand it.";
			status.classList.add("error");
			return;
		}

		const res = await fetch("/api/question-suggestions", {
			method: "POST",
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify({
				suggestion_text: text,
				suggested_type: type || null,
				suggested_options_text: options || null,
			}),
		});

		const data = await res.json().catch(() => ({}));
		if (!res.ok) {
			status.textContent =
				data.error ||
				(this._t ? this._t("ideaFailed") : "Could not send your idea.");
			status.classList.add("error");
			return;
		}

		document.getElementById("suggest-text").value = "";
		document.getElementById("suggest-options").value = "";
		document.getElementById("suggest-type").value = "";
		status.textContent = this._t
			? this._t("ideaReceived")
			: "Idea received. Thank you.";
		status.classList.add("success");
	},

	renderCharts(rows) {
		if (!rows || !rows.length) return;
		this.lastChartData = rows;

		const labels = rows.map((r) => r.label);
		const data = rows.map((r) => r.count);

		const style = getComputedStyle(document.body);
		const primary =
			style.getPropertyValue("--primary-color").trim() || "#3b82f6";
		const accent = style.getPropertyValue("--logo-accent").trim() || "#8b5cf6";
		const text = style.getPropertyValue("--text-primary").trim() || "#fff";
		const textSecondary =
			style.getPropertyValue("--text-secondary").trim() || "#94a3b8";
		const grid =
			document.documentElement.getAttribute("data-mode") === "light"
				? "rgba(0,0,0,0.08)"
				: "rgba(255,255,255,0.06)";
		const isLight =
			document.documentElement.getAttribute("data-mode") === "light";
		const tooltipBg = isLight
			? "rgba(255,255,255,0.92)"
			: "rgba(15,17,21,0.92)";

		const ctxBar = document.getElementById("bar-chart");
		const ctxPie = document.getElementById("pie-chart");

		if (window.barChart) window.barChart.destroy();
		if (window.pieChart) window.pieChart.destroy();

		if (ctxBar) {
			const ctx = ctxBar.getContext("2d");
			const makeBarFill = () => {
				const g = ctx.createLinearGradient(0, 0, 0, ctxBar.height || 260);
				g.addColorStop(0, primary);
				g.addColorStop(1, accent);
				return g;
			};
			const activeFill = makeBarFill();
			const mutedFill = isLight
				? "rgba(100,116,139,0.35)"
				: "rgba(148,163,184,0.40)";

			window.barChart = new Chart(ctxBar, {
				type: "bar",
				data: {
					labels: labels,
					datasets: [
						{
							label: "Votes",
							data: data,
							backgroundColor: activeFill,
							borderRadius: 10,
							borderSkipped: false,
							barPercentage: 0.78,
							categoryPercentage: 0.74,
						},
					],
				},
				options: {
					responsive: true,
					maintainAspectRatio: false,
					animation: { duration: 800, easing: "easeOutQuart" },
					plugins: {
						legend: { display: false },
						tooltip: {
							enabled: true,
							backgroundColor: tooltipBg,
							borderColor: grid,
							borderWidth: 1,
							titleColor: text,
							bodyColor: text,
							displayColors: false,
							padding: 10,
							cornerRadius: 10,
						},
					},
					layout: { padding: { top: 8, right: 10, bottom: 0, left: 6 } },
					scales: {
						y: {
							beginAtZero: true,
							ticks: { color: textSecondary, precision: 0 },
							grid: { color: grid },
						},
						x: {
							ticks: { color: textSecondary },
							grid: { display: false },
						},
					},
					onClick: (_evt, elems) => {
						if (!elems || !elems.length) return;
						const idx = elems[0].index;
						const ds = window.barChart.data.datasets[0];
						ds.backgroundColor = data.map((_, i) =>
							i === idx ? makeBarFill() : mutedFill,
						);
						window.barChart.update();
					},
				},
			});
		}

		if (ctxPie) {
			const palette = [
				primary,
				accent,
				isLight ? "rgba(15,23,42,0.35)" : "rgba(148,163,184,0.65)",
				isLight ? "rgba(15,23,42,0.22)" : "rgba(148,163,184,0.42)",
				isLight ? "rgba(15,23,42,0.16)" : "rgba(148,163,184,0.30)",
			];

			window.pieChart = new Chart(ctxPie, {
				type: "doughnut",
				data: {
					labels: labels,
					datasets: [
						{
							data: data,
							backgroundColor: data.map((_, i) => palette[i % palette.length]),
							borderWidth: 0,
							borderRadius: 10,
							spacing: 2,
							hoverOffset: 8,
						},
					],
				},
				options: {
					responsive: true,
					maintainAspectRatio: true,
					aspectRatio: 1,
					animation: { duration: 900, easing: "easeOutQuart" },
					cutout: "68%",
					plugins: {
						legend: {
							position: "bottom",
							labels: {
								color: text,
								usePointStyle: true,
								pointStyle: "circle",
								boxWidth: 8,
								padding: 12,
							},
						},
						tooltip: {
							enabled: true,
							backgroundColor: tooltipBg,
							borderColor: grid,
							borderWidth: 1,
							titleColor: text,
							bodyColor: text,
							displayColors: true,
							padding: 10,
							cornerRadius: 10,
						},
					},
				},
			});
		}
	},

	async submitSubscription() {
		const email = document.getElementById("sub-email").value.trim();
		const phone = document.getElementById("sub-phone").value.trim();
		const status = document.getElementById("sub-status");
        
        status.textContent = "Subscribing...";
        status.classList.remove("error", "success");

		try {
			const res = await fetch("/api/subscribe", {
				method: "POST",
				body: JSON.stringify({ email, phone }),
			});
            const data = await res.json();
            
			if (!res.ok) throw new Error(data.error || "Failed to subscribe");

			status.textContent = "You’re on the list.";
			status.classList.add("success");
            document.getElementById("subscribe-form").reset();
		} catch (e) {
			status.textContent = e.message;
			status.classList.add("error");
		}
	},

    async enablePushNotifications() {
        const btn = document.getElementById("push-btn");
        const status = document.getElementById("push-status");
        
        if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
             status.textContent = "Push notifications not supported.";
             return;
        }

        try {
            const reg = await navigator.serviceWorker.ready;
            const sub = await reg.pushManager.subscribe({
                userVisibleOnly: true,
                applicationServerKey: await this.getVapidKey()
            });
            
             await fetch("/api/subscribe-push", {
                method: "POST",
                body: JSON.stringify({ subscription: sub }),
            });
            
            btn.classList.add("hidden");
            status.textContent = "Notifications enabled!";
            status.classList.add("success");

        } catch (e) {
            console.error(e);
            status.textContent = "Could not enable notifications.";
            status.classList.add("error");
        }
    },

    async getVapidKey() {
        const res = await fetch("/api/vapid-public-key");
        const data = await res.json();
        return this.urlBase64ToUint8Array(data.publicKey);
    },

    urlBase64ToUint8Array(base64String) {
        const padding = '='.repeat((4 - base64String.length % 4) % 4);
        const base64 = (base64String + padding)
            .replace(/-/g, '+')
            .replace(/_/g, '/');
        const rawData = window.atob(base64);
        const outputArray = new Uint8Array(rawData.length);
        for (let i = 0; i < rawData.length; ++i) {
            outputArray[i] = rawData.charCodeAt(i);
        }
        return outputArray;
    },
};

window.addEventListener("DOMContentLoaded", () => {
	App.init();
});
