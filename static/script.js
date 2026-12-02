let interfaceTranslations;

function uiText(message) {
    if (!interfaceTranslations) {
        try {
            const source = document.getElementById?.("ui-translations");
            interfaceTranslations = source ? JSON.parse(source.textContent) : {};
        } catch {
            interfaceTranslations = {};
        }
    }
    return interfaceTranslations[message] || message;
}

document.addEventListener("DOMContentLoaded", () => {
    setTodayDate();
    formatTotals();
    setupDeleteConfirm();
    showToast();
    setupNavigation();
    setupFormFeedback();
    setupLanguageSwitcher();
    restoreScrollPosition();
});

function setTodayDate() {
    const dateInput = document.querySelector('input[name="date"]');
    if (!dateInput) return;

    if (!dateInput.value) {
        const now = new Date();
        const localDate = new Date(
            now.getTime() - now.getTimezoneOffset() * 60000
        );
        const today = localDate.toISOString().split("T")[0];
        dateInput.value = today;
    }
}

function formatTotals() {
    // Keep totals steady instead of replaying a count-up on every navigation.
    document.querySelectorAll(".value").forEach((element) => {
        const amount = Number(element.textContent.replace(/[¥￥,\s]/g, ""));
        if (Number.isFinite(amount)) {
            element.textContent = "¥" + amount.toLocaleString("en-US");
        }
    });
}

function setupDeleteConfirm() {
    const deleteForms = document.querySelectorAll('form[action^="/delete/"]');

    deleteForms.forEach((form) => {
        form.addEventListener("submit", (event) => {
            const confirmed = confirm(
                uiText("Are you sure you want to delete this expense?")
            );
            if (!confirmed) {
                event.preventDefault();
            }
        });
    });
}

function showToast() {
    const toast = document.querySelector(".toast");
    if (!toast) return;

    toast.classList.add("show");

    setTimeout(() => {
        toast.classList.remove("show");
    }, 2500);
}

function rememberScrollPosition() {
    try {
        sessionStorage.setItem("expense-scroll", JSON.stringify({
            path: location.pathname,
            top: window.scrollY,
            savedAt: Date.now(),
        }));
    } catch {
        // Navigation still works when browser storage is unavailable.
    }
}

function restoreScrollPosition() {
    try {
        const saved = JSON.parse(sessionStorage.getItem("expense-scroll"));
        sessionStorage.removeItem("expense-scroll");
        if (saved && saved.path === location.pathname && !location.hash &&
            Date.now() - saved.savedAt < 30000) {
            // Restore immediately; smooth scrolling is reserved for deliberate jumps.
            window.scrollTo({ top: saved.top, behavior: "instant" });
        }
    } catch {
        // Use the browser's normal scroll behavior if no position is available.
    }
}

function setupNavigation() {
    document.addEventListener("click", (event) => {
        const link = event.target.closest("a[href]");
        if (!link || event.defaultPrevented || event.button !== 0 ||
            event.metaKey || event.ctrlKey || event.shiftKey || event.altKey ||
            link.target || link.hasAttribute("download")) return;

        const next = new URL(link.href, location.href);
        if (next.origin !== location.origin) return;

        if (next.pathname === location.pathname && next.search === location.search && next.hash) {
            const menu = link.closest(".wallet-mobile-menu");
            if (menu) menu.open = false;
        } else if (next.pathname === location.pathname && !next.hash) {
            rememberScrollPosition();
        }
    });
}

function setupFormFeedback() {
    document.querySelectorAll("form").forEach((form) => {
        form.addEventListener("submit", (event) => {
            // The delete-confirmation handler runs first. Cancellation must stay usable.
            if (event.defaultPrevented) return;
            if (form.dataset.submitting === "true") {
                event.preventDefault();
                return;
            }

            rememberScrollPosition();
            form.dataset.submitting = "true";
            form.setAttribute("aria-busy", "true");
            const button = event.submitter;
            if (!button || button.tagName !== "BUTTON") return;

            button.dataset.originalText = button.textContent;
            button.dataset.originalWidth = button.style.width;
            button.style.width = button.getBoundingClientRect().width + "px";
            button.classList.add("is-submitting");
            button.setAttribute("aria-disabled", "true");
            const action = new URL(form.action, location.href).pathname;
            button.textContent = uiText(
                action === "/language" ? "Changing language…" :
                action === "/login" ? "Logging in…" :
                action === "/logout" ? "Logging out…" :
                action === "/register" ? "Creating…" :
                action.startsWith("/delete/") ? "Deleting…" :
                form.method.toLowerCase() === "get" ? "Loading…" : "Saving…"
            );
        });
    });
}

// Back/forward cache restores the actual DOM, including pending button states.
window.addEventListener("pageshow", () => {
    document.querySelectorAll('form[data-submitting="true"]').forEach((form) => {
        delete form.dataset.submitting;
        form.removeAttribute("aria-busy");
        form.querySelectorAll("button.is-submitting").forEach((button) => {
            button.textContent = button.dataset.originalText;
            button.style.width = button.dataset.originalWidth;
            button.classList.remove("is-submitting");
            button.removeAttribute("aria-disabled");
            delete button.dataset.originalText;
            delete button.dataset.originalWidth;
        });
    });
});

function setupLanguageSwitcher() {
    document.querySelectorAll(".language-switcher select").forEach((select) => {
        select.addEventListener("change", () => {
            if (select.form.dataset.submitting !== "true") {
                select.form.requestSubmit();
            }
        });
    });
}
