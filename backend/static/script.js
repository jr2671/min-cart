const API_BASE_URL = "";
let orderPollingInterval = null;
let ordersFetchPending = false;
let pendingVerifyPhone = "";
let pendingPinResetPhone = "";

window.MincartProductGallery = function MincartProductGallery(options) {
    const images = Array.isArray(options.images)
        ? options.images.filter(image => image && String(image.url || "").trim())
        : [];
    const imageElement = document.getElementById(options.imageId);
    const gallery = document.getElementById(options.galleryId);
    const badge = document.getElementById(options.badgeId);
    const thumbnails = document.getElementById(options.thumbnailsId);
    const previous = document.getElementById(options.previousId);
    const next = document.getElementById(options.nextId);
    let index = 0;

    function render() {
        if (!imageElement || !images[index]) return;
        imageElement.src = images[index].url;
        imageElement.alt = `${images[index].label || "Product"} photo`;
        imageElement.classList.remove("qv-gallery-changing");
        void imageElement.offsetWidth;
        imageElement.classList.add("qv-gallery-changing");
        if (badge) badge.textContent = `${images[index].label || "Photo"} • ${index + 1} / ${images.length}`;
        if (thumbnails) {
            thumbnails.replaceChildren();
            if (images.length > 1) {
                images.forEach((image, imageIndex) => {
                    const button = document.createElement("button");
                    button.type = "button";
                    button.className = `qv-gallery-thumb${imageIndex === index ? " active" : ""}`;
                    button.setAttribute("aria-label", `Show ${image.label || `photo ${imageIndex + 1}`}`);
                    const thumb = document.createElement("img");
                    thumb.src = image.url;
                    thumb.alt = image.label || `Photo ${imageIndex + 1}`;
                    const label = document.createElement("span");
                    label.className = "qv-gallery-thumb-label";
                    label.textContent = image.label || `Photo ${imageIndex + 1}`;
                    button.append(thumb, label);
                    button.addEventListener("click", () => {
                        index = imageIndex;
                        render();
                    });
                    thumbnails.appendChild(button);
                });
            }
        }
        const showControls = images.length > 1;
        if (previous) previous.hidden = !showControls;
        if (next) next.hidden = !showControls;
        if (badge) badge.hidden = !showControls;
    }

    function move(delta) {
        if (images.length > 1) {
            index = (index + delta + images.length) % images.length;
            render();
        }
    }

    if (previous) previous.onclick = () => move(-1);
    if (next) next.onclick = () => move(1);

    let touchStartX = 0;
    if (gallery) {
        gallery.ontouchstart = event => {
            touchStartX = event.touches[0].clientX;
        };
        gallery.ontouchend = event => {
            const delta = event.changedTouches[0].clientX - touchStartX;
            if (Math.abs(delta) > 45) move(delta > 0 ? -1 : 1);
        };
    }
    render();
};

window.MincartHistory = (function () {
    const HISTORY_KEY = "mincartView";
    let currentState = { view: "home", page: "home", scrollY: 0 };
    let applyingState = false;

    function getCurrentPage() {
        return typeof currentPage === "undefined"
            ? "home"
            : currentPage;
    }

    function normalize(state) {
        const source = state && typeof state === "object" ? state : {};
        const normalized = {
            view: source.view || "home",
            page: source.page || getCurrentPage(),
            scrollY: Number.isFinite(source.scrollY) ? source.scrollY : window.scrollY
        };
        if (source.category) normalized.category = source.category;
        if (source.productId) normalized.productId = source.productId;
        return normalized;
    }

    function sameState(left, right) {
        return left.view === right.view &&
            left.page === right.page &&
            left.category === right.category &&
            left.productId === right.productId;
    }

    function write(method, state) {
        const normalized = normalize(state);
        history[method](
            Object.assign({}, history.state || {}, { [HISTORY_KEY]: normalized }),
            "",
            window.location.pathname + window.location.search
        );
        currentState = normalized;
        return normalized;
    }

    function closeAllViews() {
        [
            "cart-modal", "cart-backdrop", "favorites-modal", "favorites-backdrop",
            "orders-modal", "orders-backdrop", "ai-chat-panel", "spin-modal",
            "spin-backdrop", "quickview-modal", "quickview-backdrop",
            "scan-modal", "scan-backdrop", "locationModal", "loginModal",
            "accountModal", "myOrdersModal", "coinWalletModal"
        ].forEach(id => {
            const element = document.getElementById(id);
            if (element) element.style.display = "none";
        });
        const categoryModal = document.getElementById("mc-new-cat-modal");
        if (categoryModal) categoryModal.hidden = true;
        if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
        document.body.classList.remove("quickview-open", "qv-cart-visible");
        document.body.style.overflow = "";
        const loginPin = document.getElementById("loginPin");
        if (loginPin) loginPin.value = "";
        const forgotPinPanel = document.getElementById("forgotPinPanel");
        if (forgotPinPanel) forgotPinPanel.style.display = "none";
        const forgotPinOtpFields = document.getElementById("forgotPinOtpFields");
        if (forgotPinOtpFields) forgotPinOtpFields.style.display = "none";
        if (typeof stopScanCamera === "function") stopScanCamera();
        if (typeof stopMiniGames === "function") stopMiniGames();
        if (typeof orderPollingInterval !== "undefined" && orderPollingInterval) {
            clearInterval(orderPollingInterval);
            orderPollingInterval = null;
        }
        if (typeof updateViewCartBar === "function") updateViewCartBar();
    }

    function restore(state) {
        const normalized = normalize(state);
        currentState = normalized;
        applyingState = true;
        closeAllViews();
        try {
            if (typeof showPage === "function") {
                showPage(normalized.page === "categories"
                    ? "categories"
                    : normalized.page === "express10" ? "express10" : "home");
            }
            switch (normalized.view) {
                case "categories":
                    if (typeof showPage === "function") showPage("categories");
                    break;
                case "express10":
                    if (typeof showPage === "function") showPage("express10");
                    break;
                case "category":
                    if (typeof window.openMcCategoryPage === "function") {
                        window.openMcCategoryPage(normalized.category);
                    }
                    break;
                case "cart":
                    if (typeof toggleCart === "function") toggleCart();
                    break;
                case "favorites":
                    if (typeof toggleFavoritesModal === "function") toggleFavoritesModal();
                    break;
                case "orders":
                    if (typeof toggleOrdersModal === "function") toggleOrdersModal();
                    break;
                case "ai":
                    if (typeof toggleAIChat === "function") toggleAIChat();
                    break;
                case "spin":
                    if (typeof toggleSpinModal === "function") toggleSpinModal();
                    break;
                case "quickview":
                    if (typeof openQuickView === "function") openQuickView(normalized.productId);
                    break;
                case "scan":
                    if (typeof toggleScanModal === "function") toggleScanModal();
                    break;
                case "location":
                    if (typeof openLocationModal === "function") openLocationModal();
                    break;
                case "login":
                    if (typeof window.openLoginModal === "function") window.openLoginModal();
                    break;
                case "account":
                    if (typeof openMincartAccount === "function") openMincartAccount();
                    break;
                case "account-orders":
                    if (typeof openAccountOrders === "function") openAccountOrders();
                    break;
                case "wallet":
                    if (typeof openMinCoinsWallet === "function") openMinCoinsWallet();
                    break;
                case "settings":
                    if (typeof toggleSettings === "function") toggleSettings();
                    break;
                case "my-orders":
                    if (typeof window.openMyOrdersModal === "function") window.openMyOrdersModal();
                    break;
                case "search": {
                    const searchInput = document.getElementById("search-input");
                    if (searchInput) searchInput.focus();
                    break;
                }
            }
        } finally {
            applyingState = false;
        }
        window.requestAnimationFrame(() => {
            window.scrollTo(0, normalized.scrollY || 0);
        });
    }

    function init() {
        currentState = normalize({ view: "home", page: "home" });
        write("replaceState", currentState);
        window.addEventListener("popstate", event => {
            const state = event.state && event.state[HISTORY_KEY];
            restore(state || { view: "home", page: "home" });
        });
    }

    return {
        init,
        push: function (state) {
            if (applyingState) return currentState;
            const normalized = normalize(state);
            if (sameState(currentState, normalized)) return currentState;
            return write("pushState", normalized);
        },
        replace: function (state) {
            if (applyingState) return currentState;
            return write("replaceState", state);
        },
        back: function () {
            if (currentState.view === "home") return false;
            history.back();
            return true;
        },
        isApplying: function () {
            return applyingState;
        },
        current: function () {
            return currentState;
        }
    };
})();

window.MincartHistory.init();

const pageSearchInput = document.getElementById("search-input");
if (pageSearchInput) {
    pageSearchInput.addEventListener("focus", () => {
        if (!window.MincartHistory.isApplying()) {
            window.MincartHistory.push({ view: "search", page: currentPage });
        }
    });
}

window.aiChatRequest = async function (messages, cart) {
    const language = localStorage.getItem("mincart_lang") || "both";
    const csrfInput = document.querySelector("#ai-chat-form input[name='csrfmiddlewaretoken']");
    const response = await fetch(`${API_BASE_URL}/api/ai-chat/`, {
        method: "POST",
        credentials: "same-origin",
        headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfInput ? csrfInput.value : ""
        },
        body: JSON.stringify({ messages, cart, language })
    });

    const contentType = response.headers.get("content-type") || "";
    if (!contentType.toLowerCase().includes("application/json")) {
        throw new Error("AI server ne invalid response diya. Please try again.");
    }

    const result = await response.json();
    if (!response.ok) {
        throw new Error(result.error || result.message || "Gemini request failed.");
    }
    return result;
};

window.MincartCartStorage = Object.freeze({
    read: function () {
        const stored = localStorage.getItem("mincart_cart");
        if (!stored) return {};
        const cart = JSON.parse(stored);
        return cart && typeof cart === "object" && !Array.isArray(cart) ? cart : {};
    },
    write: function (cart) {
        localStorage.setItem("mincart_cart", JSON.stringify(cart));
    }
});

(function () {
    const searchInput = document.getElementById("searchInput");
    if (searchInput) {
        searchInput.addEventListener("input", function () {
            const query = this.value.toLowerCase();
            const cards = document.querySelectorAll(".product-card");

            cards.forEach(card => {
                const name = card.querySelector(".product-name");
                if (name) card.style.display = name.innerText.toLowerCase().includes(query) ? "flex" : "none";
            });
        });
    }

    function filterCategory(category, clickedBtn) {
        document.querySelectorAll(".cat-btn").forEach(btn => btn.classList.remove("active"));
        if (clickedBtn) clickedBtn.classList.add("active");
        const normalize = value => String(value || "").trim().toLowerCase();
        const selected = normalize(category);

        document.querySelectorAll(".product-card").forEach(card => {
            card.style.display = selected === "all" ||
                normalize(card.getAttribute("data-category")) === selected
                ? "flex"
                : "none";
        });
    }

    if (typeof window.filterCategory !== "function") window.filterCategory = filterCategory;
})();

function applyQuickCoupon(code) {
    const input = document.getElementById("couponInput") ||
        document.getElementById("coupon-input");
    if (input) {
        input.value = code;
        input.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    if (typeof window.quickCoupon === "function") {
        window.quickCoupon(code);
    }
}

function filterByDiscount(discount) {
    if (typeof window.openMcCategoryPage === "function") {
        window.openMcCategoryPage("Top Deals");
        return;
    }
    if (typeof window.selectCategory === "function") {
        window.selectCategory("Top Deals");
    }
}

window.applyQuickCoupon = applyQuickCoupon;
window.filterByDiscount = filterByDiscount;

async function submitFinalOrder(event) {
    return window.placeOrder(event);
}

window.openLoginModal = function () {
    const modal = document.getElementById("loginModal");
    const emailInput = document.getElementById("loginEmail");
    const phoneInput = document.getElementById("loginPhone");
    if (!modal) return;

    let savedUser = null;
    let savedPhone = "";
    try {
        savedUser = JSON.parse(localStorage.getItem("mincart_user") || "null");
        savedPhone = localStorage.getItem("mp_phone") || "";
    } catch (error) {
        console.warn("Could not read Min-Cart profile.", error);
    }
    modal.style.display = "flex";
    if (emailInput && savedUser?.email) emailInput.value = savedUser.email;
    if (phoneInput) phoneInput.value = savedUser?.phone || savedPhone;
    const nameInput = document.getElementById("loginName");
    const addressInput = document.getElementById("loginAddress");
    if (nameInput && savedUser?.name) nameInput.value = savedUser.name;
    if (addressInput && savedUser?.house_address) addressInput.value = savedUser.house_address;
    document.getElementById("loginPin")?.focus();
    window.MincartHistory.push({ view: "login", page: currentPage });
};

window.openMyOrdersModal = function () {
    if (typeof openAccountOrders === "function") {
        openAccountOrders();
        return;
    }
    const modal = document.getElementById("myOrdersModal");
    if (!modal) return;
    modal.style.display = "flex";
    if (localStorage.getItem("mincart_customer_token")) {
        showCustomerOrdersView();
    } else {
        showCustomerAuthView();
    }
    window.MincartHistory.push({ view: "my-orders", page: currentPage });
};

window.closeLoginModal = function (skipHistory = false) {
    if (!skipHistory && window.MincartHistory.current().view === "login") {
        window.MincartHistory.back();
        return;
    }
    const modal = document.getElementById("loginModal");
    if (modal) modal.style.display = "none";
    const pinInput = document.getElementById("loginPin");
    if (pinInput) pinInput.value = "";
    window.cancelForgotPin();
};

window.showForgotPin = function () {
    window.cancelForgotPin();
    const panel = document.getElementById("forgotPinPanel");
    const phoneInput = document.getElementById("forgotPinPhone");
    const loginPhone = document.getElementById("loginPhone");
    if (phoneInput && loginPhone) phoneInput.value = loginPhone.value.trim();
    if (panel) panel.style.display = "block";
};

window.cancelForgotPin = function () {
    pendingPinResetPhone = "";
    const panel = document.getElementById("forgotPinPanel");
    const otpFields = document.getElementById("forgotPinOtpFields");
    if (panel) panel.style.display = "none";
    if (otpFields) otpFields.style.display = "none";
    ["forgotPinPhone", "forgotPinOtp", "forgotPinNewPin", "forgotPinConfirmPin"].forEach(id => {
        const input = document.getElementById(id);
        if (input) {
            input.value = "";
            input.disabled = false;
        }
    });
    const status = document.getElementById("forgotPinStatus");
    if (status) {
        status.textContent = "";
        status.style.color = "#b91c1c";
    }
};

window.sendPinResetOtp = async function () {
    const phoneInput = document.getElementById("forgotPinPhone");
    const sendButton = document.getElementById("sendPinResetOtpBtn");
    const status = document.getElementById("forgotPinStatus");
    const phone = phoneInput ? phoneInput.value.trim() : "";
    if (!/^[6-9]\d{9}$/.test(phone)) {
        if (status) status.textContent = "Registered 10-digit mobile number dalein.";
        return;
    }
    if (sendButton) sendButton.disabled = true;
    if (status) status.textContent = "OTP bheja ja raha hai...";

    try {
        const response = await fetch("/api/customer/send-otp/", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({phone})
        });
        const result = await response.json();
        if (!response.ok || !result.success) {
            throw new Error(result.message || "OTP nahi bheja ja saka.");
        }
        pendingPinResetPhone = phone;
        if (phoneInput) phoneInput.disabled = true;
        const otpFields = document.getElementById("forgotPinOtpFields");
        if (otpFields) otpFields.style.display = "block";
        const otpInput = document.getElementById("forgotPinOtp");
        if (otpInput) otpInput.focus();
        if (status) {
            status.style.color = "#0c831f";
            status.textContent = result.dev_otp
                ? `${result.message} (Test OTP: ${result.dev_otp})`
                : result.message;
        }
    } catch (error) {
        if (status) {
            status.style.color = "#b91c1c";
            status.textContent = error.message || "OTP nahi bheja ja saka.";
        }
    } finally {
        if (sendButton) sendButton.disabled = false;
    }
};

window.submitPinReset = async function () {
    const otp = document.getElementById("forgotPinOtp");
    const newPin = document.getElementById("forgotPinNewPin");
    const confirmPin = document.getElementById("forgotPinConfirmPin");
    const resetButton = document.getElementById("resetPinBtn");
    const status = document.getElementById("forgotPinStatus");
    const pinValue = newPin ? newPin.value.trim() : "";
    const confirmValue = confirmPin ? confirmPin.value.trim() : "";

    if (!pendingPinResetPhone) {
        if (status) status.textContent = "Pehle mobile number par OTP mangwayein.";
        return;
    }
    if (!otp || !/^\d{4}$/.test(otp.value.trim())) {
        if (status) status.textContent = "Sahi 4-digit OTP dalein.";
        return;
    }
    if (!/^\d{4}$/.test(pinValue)) {
        if (status) status.textContent = "Naya PIN exactly 4 digits ka hona chahiye.";
        return;
    }
    if (pinValue !== confirmValue) {
        if (status) status.textContent = "Dono PIN match nahi karte.";
        return;
    }
    if (resetButton) resetButton.disabled = true;
    if (status) status.textContent = "PIN reset ho raha hai...";

    try {
        const response = await fetch("/api/customer/reset-pin/", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                phone: pendingPinResetPhone,
                otp: otp.value.trim(),
                new_pin: pinValue
            })
        });
        const result = await response.json();
        if (!response.ok || !result.success) {
            throw new Error(result.message || "PIN reset nahi ho saka.");
        }
        const loginPhone = document.getElementById("loginPhone");
        const loginPin = document.getElementById("loginPin");
        const loginMessage = document.getElementById("loginMessage");
        if (loginPhone) loginPhone.value = pendingPinResetPhone;
        if (loginPin) loginPin.value = "";
        window.cancelForgotPin();
        if (loginMessage) {
            loginMessage.style.color = "#0c831f";
            loginMessage.textContent = result.message;
        }
    } catch (error) {
        if (status) {
            status.style.color = "#b91c1c";
            status.textContent = error.message || "PIN reset nahi ho saka.";
        }
    } finally {
        if (resetButton) resetButton.disabled = false;
    }
};

window.closeMyOrdersModal = function (skipHistory = false) {
    if (!skipHistory && window.MincartHistory.current().view === "my-orders") {
        window.MincartHistory.back();
        return;
    }
    const modal = document.getElementById("myOrdersModal");
    if (modal) modal.style.display = "none";
    if (orderPollingInterval) {
        clearInterval(orderPollingInterval);
        orderPollingInterval = null;
    }
};

window.submitCustomerLogin = async function () {
    const phone = document.getElementById("loginPhone").value.trim();
    const email = document.getElementById("loginEmail").value.trim();
    const pin = document.getElementById("loginPin").value.trim();
    const message = document.getElementById("loginMessage");
    const button = document.getElementById("loginSubmitBtn");

    document.getElementById("mincart-login-phone").value = phone;
    document.getElementById("mincart-login-email").value = email;
    document.getElementById("mincart-login-pin").value = pin;
    document.getElementById("mincart-login-name").value = document.getElementById("loginName").value.trim();
    document.getElementById("mincart-login-address").value = document.getElementById("loginAddress").value.trim();
    if (message) message.textContent = "";
    if (button) button.disabled = true;

    try {
        const loggedIn = await window.customerLogin();
        if (loggedIn) {
            window.closeLoginModal(true);
            window.openMyOrdersModal();
        }
    } catch (error) {
        if (message) message.textContent = error.message || "Min-Cart login failed.";
    } finally {
        if (button) button.disabled = false;
    }
};

function showCustomerAuthView() {
    const authBox = document.getElementById("custAuthBox");
    const ordersBox = document.getElementById("myOrdersContainer");
    const logoutButton = document.getElementById("custLogoutBtn");
    if (authBox) authBox.style.display = "block";
    if (ordersBox) ordersBox.style.display = "none";
    if (logoutButton) logoutButton.style.display = "none";
    window.resetOtpStep();
}

function showCustomerOrdersView() {
    const authBox = document.getElementById("custAuthBox");
    const ordersBox = document.getElementById("myOrdersContainer");
    const logoutButton = document.getElementById("custLogoutBtn");
    if (authBox) authBox.style.display = "none";
    if (ordersBox) ordersBox.style.display = "block";
    if (logoutButton) logoutButton.style.display = "inline-block";
    window.fetchMyOrders();
    if (orderPollingInterval) clearInterval(orderPollingInterval);
    orderPollingInterval = setInterval(window.fetchMyOrders, 15000);
}

window.resetOtpStep = function () {
    const phoneStep = document.getElementById("phoneInputStep");
    const otpStep = document.getElementById("otpInputStep");
    const errorBox = document.getElementById("custAuthErr");
    const otpInput = document.getElementById("loginOtpInput");
    if (phoneStep) phoneStep.style.display = "block";
    if (otpStep) otpStep.style.display = "none";
    if (errorBox) errorBox.textContent = "";
    if (otpInput) otpInput.value = "";
    pendingVerifyPhone = "";
};

window.sendCustomerOTP = async function () {
    const phoneInput = document.getElementById("loginPhoneInput");
    const errorBox = document.getElementById("custAuthErr");
    const phone = phoneInput ? phoneInput.value.trim() : "";
    if (errorBox) errorBox.textContent = "";
    try {
        const response = await fetch("/api/customer/send-otp/", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({phone})
        });
        const result = await response.json();
        if (!response.ok || !result.success) {
            throw new Error(result.message || "Could not send verification OTP.");
        }
        pendingVerifyPhone = phone;
        const phoneStep = document.getElementById("phoneInputStep");
        const otpStep = document.getElementById("otpInputStep");
        const sentMessage = document.getElementById("otpSentMsg");
        if (phoneStep) phoneStep.style.display = "none";
        if (otpStep) otpStep.style.display = "block";
        if (sentMessage) {
            sentMessage.textContent = result.dev_otp
                ? `${result.message} (Test OTP: ${result.dev_otp})`
                : result.message;
        }
    } catch (error) {
        if (errorBox) errorBox.textContent = error.message || "Could not send verification OTP.";
    }
};

window.verifyCustomerOTP = async function () {
    const otpInput = document.getElementById("loginOtpInput");
    const errorBox = document.getElementById("custAuthErr");
    const otp = otpInput ? otpInput.value.trim() : "";
    if (errorBox) errorBox.textContent = "";
    try {
        const response = await fetch("/api/customer/verify-otp/", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({phone: pendingVerifyPhone, otp})
        });
        const result = await response.json();
        if (!response.ok || !result.success || !result.token) {
            throw new Error(result.message || "Could not verify OTP.");
        }
        localStorage.setItem("mincart_customer_token", result.token);
        localStorage.setItem("mincart_customer_phone", result.phone);
        showCustomerOrdersView();
    } catch (error) {
        if (errorBox) errorBox.textContent = error.message || "Could not verify OTP.";
    }
};

function appendOrderText(parent, tagName, text, styles) {
    const element = document.createElement(tagName);
    element.textContent = text;
    if (styles) element.style.cssText = styles;
    parent.append(element);
    return element;
}

function renderCustomerOrders(orders) {
    const box = document.getElementById("myOrdersContainer");
    if (!box) return;
    box.replaceChildren();
    if (!orders.length) {
        appendOrderText(box, "p", "Is number par abhi tak koi order nahi hai.", "text-align:center; padding:24px; color:#6b7280;");
        return;
    }
    orders.forEach(order => {
        const card = document.createElement("article");
        card.style.cssText = "border:1px solid #e5e7eb; border-radius:12px; padding:14px; margin-bottom:12px; background:#fafafa;";
        const heading = document.createElement("div");
        heading.style.cssText = "display:flex; justify-content:space-between; gap:8px; font-weight:800; color:#111827;";
        appendOrderText(heading, "span", `Order #${order.order_id || "—"}`);
        appendOrderText(heading, "span", order.total_amount == null ? "" : `₹${order.total_amount}`);
        card.append(heading);
        const status = String(order.order_status || "Order Placed");
        appendOrderText(card, "div", status, "color:#64748b; font-size:12px; margin-top:6px;");
        const normalizedStatus = status.toLowerCase().replace(/[_-]+/g, " ");
        let currentStage = -1;
        if (normalizedStatus.indexOf("delivered") !== -1) currentStage = 3;
        else if (normalizedStatus.indexOf("out for delivery") !== -1 || normalizedStatus.indexOf("shipped") !== -1) currentStage = 2;
        else if (normalizedStatus.indexOf("packed") !== -1 || normalizedStatus.indexOf("preparing") !== -1) currentStage = 1;
        else if (normalizedStatus.indexOf("placed") !== -1 || normalizedStatus.indexOf("confirmed") !== -1 || normalizedStatus.indexOf("pending") !== -1) currentStage = 0;
        if (currentStage >= 0) {
            const progress = document.createElement("div");
            progress.style.cssText = "display:flex; gap:4px; margin-top:10px;";
            ["Order Placed", "Packed", "Out for Delivery", "Delivered"].forEach((label, index) => {
                const step = document.createElement("div");
                step.style.cssText = "flex:1; min-width:0; text-align:center;";
                const bar = document.createElement("div");
                bar.style.cssText = `height:5px; border-radius:4px; margin-bottom:4px; background:${index <= currentStage ? "#0c831f" : "#e5e7eb"};`;
                const caption = document.createElement("span");
                caption.textContent = label;
                caption.style.cssText = `font-size:9px; color:${index <= currentStage ? "#065f46" : "#9ca3af"};`;
                step.append(bar, caption);
                progress.append(step);
            });
            card.append(progress);
        }
        if (order.delivery_otp) {
            appendOrderText(card, "div", `🔑 Rider ko dene wala Delivery OTP: ${order.delivery_otp}`, "font-size:13px; font-weight:700; color:#b45309; background:#fef3c7; padding:8px; border-radius:8px; margin-top:8px;");
        }
        const items = Array.isArray(order.items)
            ? order.items.map(item => `${item.qty || 1}× ${item.name || "Item"}`).join(", ")
            : "";
        if (items) appendOrderText(card, "div", `🛒 ${items}`, "color:#475569; font-size:12px; margin-top:8px;");
        const details = [order.payment_method, order.created_at, order.house_address].filter(Boolean).join(" • ");
        if (details) appendOrderText(card, "div", details, "color:#6b7280; font-size:11px; margin-top:5px;");
        box.append(card);
    });
}

window.fetchMyOrders = async function () {
    if (ordersFetchPending) return;
    const token = localStorage.getItem("mincart_customer_token");
    const box = document.getElementById("myOrdersContainer");
    if (!token) {
        showCustomerAuthView();
        return;
    }
    if (box) box.textContent = "Orders load ho rahe hain...";
    ordersFetchPending = true;
    try {
        const response = await fetch("/api/customer/my-orders/", {
            headers: {Authorization: `Bearer ${token}`}
        });
        const result = await response.json();
        if (response.status === 401 || response.status === 403) {
            localStorage.removeItem("mincart_customer_token");
            localStorage.removeItem("mincart_customer_phone");
            if (orderPollingInterval) {
                clearInterval(orderPollingInterval);
                orderPollingInterval = null;
            }
            showCustomerAuthView();
            const errorBox = document.getElementById("custAuthErr");
            if (errorBox) errorBox.textContent = result.message || "Session expired. Verify your number again.";
            return;
        }
        if (!response.ok || !result.success) throw new Error(result.message || "Could not load orders.");
        renderCustomerOrders(Array.isArray(result.orders) ? result.orders : []);
    } catch (error) {
        if (box) box.textContent = error.message || "Could not load orders.";
    } finally {
        ordersFetchPending = false;
    }
};

window.logoutCustomer = function () {
    localStorage.removeItem("mincart_customer_token");
    localStorage.removeItem("mincart_customer_phone");
    if (orderPollingInterval) {
        clearInterval(orderPollingInterval);
        orderPollingInterval = null;
    }
    showCustomerAuthView();
};

window.applySavedCustomerProfile = function () {
    let user = null;
    try {
        user = JSON.parse(localStorage.getItem("mincart_user") || "null");
    } catch (error) {
        console.warn("Could not read saved Min-Cart session.", error);
        return;
    }

    const loginButton = document.getElementById("navLoginBtn");
    if (loginButton) {
        loginButton.style.display = "inline-flex";
        loginButton.textContent = user?.auth_token
            ? `👤 ${user.name || user.phone}`
            : "👤 Login";
    }

    if (!user?.auth_token) return;
    const nameInput = document.getElementById("cust-name");
    const phoneInput = document.getElementById("cust-phone");
    const addressInput = document.getElementById("cust-address");
    if (nameInput && user.name) nameInput.value = user.name;
    if (phoneInput && user.phone) phoneInput.value = user.phone;
    if (addressInput && user.house_address) addressInput.value = user.house_address;
};

window.addEventListener("DOMContentLoaded", window.applySavedCustomerProfile, {once: true});

/*
 * Secure live category browser for the home page.
 * Uses the Django endpoint and DOM APIs instead of HTML string injection.
 */
(function initSecureMcHomeBlocks() {
    "use strict";

    const CATEGORY_NAMES = Object.freeze([
        "Top Deals",
        "Groceries & Kitchen",
        "Snacks & Drinks",
        "Stationery & Copy-Pen",
        "Skin & Hair Care",
        "Buy 1 Get 1",
        "Hardware"
    ]);
    const FALLBACK_IMAGE = "/static/images/min-cart-logo.svg";
    const MP_DEAL_FALLBACKS = Object.freeze([
        {
            id: 1,
            product_id: "MP-DEAL-1",
            name: "Fresh Grocery Combo",
            category: "Groceries",
            price: 149,
            mrp: 229,
            unit: "Combo",
            image_url: FALLBACK_IMAGE,
            in_stock: true,
            is_bogo: false
        },
        {
            id: 2,
            product_id: "MP-DEAL-2",
            name: "Daily Snacks Pack",
            category: "Snacks",
            price: 99,
            mrp: 159,
            unit: "Pack",
            image_url: FALLBACK_IMAGE,
            in_stock: true,
            is_bogo: false
        },
        {
            id: 3,
            product_id: "MP-DEAL-3",
            name: "Stationery Essentials",
            category: "Stationery",
            price: 79,
            mrp: 129,
            unit: "Set",
            image_url: FALLBACK_IMAGE,
            in_stock: true,
            is_bogo: false
        }
    ]);
    let mcAllProducts = [];
    let ALL_PRODUCTS = [];
    let CURRENT_CATEGORY = "Groceries";
    let mpTopDealsPercent = 40;
    let mcActiveModalTab = "Top Deals";
    let mcPreviousFocus = null;
    let mcPreviousOverflow = "";

    function normalizeCategoryName(categoryName, productName = "") {
        const category = String(categoryName || "").trim().toLowerCase();
        const name = String(productName || "").trim().toLowerCase();
        const stationeryName = /stationery|notebook|pen|pencil|copy|sticky notes|glue|scissors/.test(name);
        if (stationeryName || ["stationery", "stationery & copy-pen"].includes(category)) {
            return "Stationery & Copy-Pen";
        }
        if ([
            "groceries", "grocery", "grocery & kitchen", "groceries & kitchen",
            "grocery & stationery", "kitchen", "dairy", "bread", "milk"
        ].includes(category)) {
            return "Groceries & Kitchen";
        }
        if ([
            "snacks", "snacks & fast food", "snacks & drinks", "drinks", "beverages"
        ].includes(category)) {
            return "Snacks & Drinks";
        }
        if (["skin care", "hair care", "skin & hair care", "personal care"].includes(category)) {
            return "Skin & Hair Care";
        }
        if (category === "hardware") return "Hardware";
        if (category === "dairy") return "Groceries & Kitchen";
        return String(categoryName || "Other").trim();
    }

    function mcEsc(value) {
        return String(value == null ? "" : value).replace(/[&<>"']/g, character => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        }[character]));
    }

    function mcSafeImg(value) {
        const fallback = FALLBACK_IMAGE;
        if (typeof value !== "string") return fallback;
        const source = value.trim();
        if (!source) return fallback;

        if (/^data:image\/(?:png|jpeg|jpg|webp|gif);base64,/i.test(source)) {
            return source;
        }

        try {
            const url = new URL(source, window.location.origin);
            const isSameOrigin = url.origin === window.location.origin;
            return url.protocol === "https:" || isSameOrigin ? url.href : fallback;
        } catch (error) {
            console.warn("Ignored invalid product image URL.", error);
            return fallback;
        }
    }

    function normalizeProducts(products) {
        if (!Array.isArray(products)) return [];

        return products.reduce((normalized, product, index) => {
            if (!product || typeof product !== "object") return normalized;

            const productId = String(product.product_id || product._id || product.id || "").trim();
            const price = Number(product.price);
            const rawMrp = Number(product.mrp);
            if (!productId || !Number.isFinite(price) || price < 0) return normalized;

            const mrp = Number.isFinite(rawMrp) && rawMrp >= price ? rawMrp : price;
            normalized.push({
                id: index + 1,
                product_id: productId,
                name: String(product.name || "Unnamed product").trim(),
                category: normalizeCategoryName(product.category, product.name),
                price,
                mrp,
                unit: String(product.unit || "").trim(),
                stock: Number.isFinite(Number(product.stock))
                    ? Math.max(0, Math.floor(Number(product.stock)))
                    : 0,
                in_stock: product.in_stock === true && Number(product.stock) > 0,
                is_top_deal: product.is_top_deal === true ||
                    String(product.is_top_deal || "").toLowerCase() === "true",
                image_url: String(
                    product.image_url || product.image || product.img || FALLBACK_IMAGE
                ).trim(),
                is_bogo: product.is_bogo === true ||
                    String(product.is_bogo || "").toLowerCase() === "true"
            });
            return normalized;
        }, []);
    }

    function mcFilterByGroup(groupName) {
        const group = String(groupName || "").trim().toLowerCase();
        const category = product => String(product.category || "").trim().toLowerCase();
        const name = product => String(product.name || "").trim().toLowerCase();

        if (group === "top deals") {
            return mcAllProducts
                .filter(product => product.is_top_deal || product.mrp > product.price)
                .sort((a, b) => (
                    (b.mrp - b.price) / (b.mrp || 1) -
                    (a.mrp - a.price) / (a.mrp || 1)
                ));
        }
        const normalizedGroup = normalizeCategoryName(groupName);
        if (["groceries & kitchen", "snacks & drinks", "stationery & copy-pen",
            "skin & hair care", "hardware"].includes(normalizedGroup.toLowerCase())) {
            return mcAllProducts.filter(product =>
                normalizeCategoryName(product.category, product.name) === normalizedGroup
            );
        }
        if (group === "buy 1 get 1") {
            return mcAllProducts.filter(product =>
                product.is_bogo || /(?:bogo|buy\s*1|get\s*1|combo)/i.test(name(product))
            );
        }
        if (group === "all") return mcAllProducts.slice();
        return mcAllProducts.filter(product =>
            normalizeCategoryName(product.category, product.name).toLowerCase() === group
        );
    }

    function createMcProductCard(product) {
        const card = document.createElement("article");
        card.className = "mc-new-product-card";
        card.dataset.mcProductId = String(product.id);
        card.setAttribute("aria-label", `View ${product.name}`);
        card.tabIndex = 0;
        card.setAttribute("role", "group");

        const image = document.createElement("img");
        image.className = "mc-new-product-thumb";
        image.src = mcSafeImg(product.image_url);
        image.alt = product.name;
        image.loading = "lazy";
        image.decoding = "async";
        image.referrerPolicy = "no-referrer";
        image.addEventListener("error", () => {
            image.src = FALLBACK_IMAGE;
        }, { once: true });

        const name = document.createElement("span");
        name.className = "mc-new-product-name";
        name.textContent = product.name;

        const meta = document.createElement("span");
        meta.className = "mc-new-product-meta";
        const unit = document.createElement("span");
        unit.textContent = product.unit || "Product";
        const price = document.createElement("span");
        price.className = "mc-new-product-price";
        price.textContent = `₹${product.price.toLocaleString("en-IN")}`;
        meta.append(unit, price);

        const actions = document.createElement("div");
        actions.className = "mc-new-product-actions";
        const addButton = document.createElement("button");
        addButton.type = "button";
        addButton.className = "mc-new-add-btn";
        addButton.textContent = product.in_stock ? "Add to Cart" : "Out of Stock";
        addButton.disabled = !product.in_stock;
        addButton.addEventListener("click", event => {
            event.stopPropagation();
            handleAddToCart(product);
        });
        const buyButton = document.createElement("button");
        buyButton.type = "button";
        buyButton.className = "mc-new-buy-btn";
        buyButton.textContent = "Buy Now";
        buyButton.disabled = !product.in_stock;
        buyButton.addEventListener("click", event => {
            event.stopPropagation();
            handleBuyNow(product);
        });
        actions.append(addButton, buyButton);

        card.append(image, name, meta, actions);
        card.addEventListener("keydown", event => {
            if (
                event.target === card &&
                (event.key === "Enter" || event.key === " ")
            ) {
                event.preventDefault();
                openProductDetail(product.product_id);
            }
        });
        return card;
    }

    function showMcEmptyState(container, message) {
        const empty = document.createElement("div");
        empty.className = "mc-new-empty-state";
        empty.textContent = message;
        container.replaceChildren(empty);
    }

    function renderMcHomeSections() {
        const rows = [
            { elId: "row-gk", group: "Groceries & Kitchen" },
            { elId: "row-sd", group: "Snacks & Drinks" },
            { elId: "row-st", group: "Stationery & Copy-Pen" }
        ];

        rows.forEach(row => {
            const container = document.getElementById(row.elId);
            if (!container) return;
            const fragment = document.createDocumentFragment();
            const categoryProducts = mcFilterByGroup(row.group);
            categoryProducts.slice(0, 10).forEach(product => {
                fragment.appendChild(createMcProductCard(product));
            });
            container.replaceChildren(fragment);
            if (typeof window.syncCategoryCartControls === "function") {
                window.syncCategoryCartControls();
            }
            const seeAllButton = container.parentElement?.querySelector(".mc-new-see-all");
            if (seeAllButton) seeAllButton.hidden = categoryProducts.length === 0;
            if (!categoryProducts.length) {
                showMcEmptyState(container, "इस श्रेणी में अभी उत्पाद उपलब्ध नहीं हैं।");
            }
        });
    }

        let mpDealInterval = null;
        let mpDealIndex = 0;
        let mpDealPaused = false;
        let mpDeals = [];
        let mpDealsInitialized = false;
        let mpDealSwitchToken = 0;

            function getMpDeals() {
                const liveDeals = mcAllProducts.filter(product =>
                    product.in_stock === true && product.mrp > product.price
                );
                return liveDeals.length ? liveDeals : MP_DEAL_FALLBACKS.slice();
            }

            function createMpDealCard(product) {
                const content = document.createElement("div");
                content.className = "td-deal-content is-entering";

                const mrp = document.createElement("div");
                mrp.className = "td-mrp-pill";
                mrp.textContent = `₹${product.mrp.toLocaleString("en-IN")}`;
                const price = document.createElement("div");
                price.className = "td-price-pill";
                price.textContent = `₹${product.price.toLocaleString("en-IN")}`;
                const title = document.createElement("div");
                title.className = "td-name";
                title.textContent = product.name;

                const imageBox = document.createElement("div");
                imageBox.className = "td-img-box";
                const image = document.createElement("img");
                image.src = mcSafeImg(product.image_url);
                image.alt = product.name;
                image.loading = "eager";
                image.decoding = "async";
                image.referrerPolicy = "no-referrer";
                image.addEventListener("error", () => {
                    image.src = FALLBACK_IMAGE;
                }, { once: true });
                imageBox.appendChild(image);

                content.append(mrp, price, title, imageBox);

                content.addEventListener("click", () => {
                    if (typeof window.openQuickView === "function") {
                        window.openQuickView(product);
                    }
                });
                return content;
            }

            function updateMpDealDots() {
                const dots = document.getElementById("tdDots");
                if (!dots) return;
                const fragment = document.createDocumentFragment();
                mpDeals.forEach((product, index) => {
                    const dot = document.createElement("span");
                    dot.className = "td-dot";
                    dot.classList.toggle("active", index === mpDealIndex);
                    dot.setAttribute("aria-hidden", "true");
                    fragment.appendChild(dot);
                });
                dots.replaceChildren(fragment);
            }

            function preloadMpDealImages() {
                mpDeals.forEach(product => {
                    const image = new Image();
                    image.src = mcSafeImg(product.image_url);
                });
            }

            async function showMpDeal(index) {
                const stage = document.getElementById("tdSlideStage");
                if (!stage || !mpDeals.length) return;
                const nextIndex = (index + mpDeals.length) % mpDeals.length;
                const nextProduct = mpDeals[nextIndex];
                const switchToken = ++mpDealSwitchToken;
                const preloader = new Image();
                preloader.src = mcSafeImg(nextProduct.image_url);
                try {
                    if (typeof preloader.decode === "function") {
                        await preloader.decode();
                    } else {
                        await new Promise(resolve => {
                            preloader.onload = resolve;
                            preloader.onerror = resolve;
                        });
                    }
                } catch (error) {
                    console.warn("Could not preload Top Deals image.", error);
                }
                if (switchToken !== mpDealSwitchToken) return;
                mpDealIndex = nextIndex;
                const card = createMpDealCard(nextProduct);
                stage.replaceChildren(card);
                updateMpDealDots();
                requestAnimationFrame(() => {
                    requestAnimationFrame(() => card.classList.remove("is-entering"));
                });
            }

            function stopMpDealRotation() {
                if (mpDealInterval !== null) {
                    clearInterval(mpDealInterval);
                    mpDealInterval = null;
                }
            }

            function startMpDealRotation() {
                stopMpDealRotation();
                if (mpDealPaused || document.hidden || mpDeals.length < 2) return;
                mpDealInterval = setInterval(() => {
                    showMpDeal(mpDealIndex + 1);
                }, 2500);
            }

        function initMpDealsBento() {
                const section = document.querySelector(".blinkit-bento-wrapper");
                const stage = document.getElementById("tdSlideStage");
                if (!section || !stage) return;
                if (mpDealsInitialized) {
                    mpDeals = getMpDeals();
                    showMpDeal(0);
                    startMpDealRotation();
                    return;
                }
                mpDealsInitialized = true;
                mpDeals = getMpDeals();
                preloadMpDealImages();
                mpDealIndex = 0;
                showMpDeal(0);

                section.addEventListener("mouseenter", () => {
                    mpDealPaused = true;
                    stopMpDealRotation();
                });
                section.addEventListener("mouseleave", () => {
                    mpDealPaused = false;
                    startMpDealRotation();
                });
                section.addEventListener("touchstart", () => {
                    mpDealPaused = true;
                    stopMpDealRotation();
                }, { passive: true });
                section.addEventListener("touchend", () => {
                    mpDealPaused = false;
                    startMpDealRotation();
                }, { passive: true });

                document.addEventListener("visibilitychange", () => {
                    if (document.hidden) stopMpDealRotation();
                    else startMpDealRotation();
                });

                section.querySelectorAll("[data-mp-category]").forEach(button => {
                    button.addEventListener("click", () => {
                        const category = button.dataset.mpCategory;
                        if (["Groceries", "Snacks", "Stationery", "Top Deals"].includes(category)) {
                            openMcCategoryPage(category);
                            return;
                        }
                        if (typeof window.filterCategory === "function") {
                            window.filterCategory(category, null);
                            const productsSection = document.getElementById("products-section");
                            if (productsSection) {
                                productsSection.scrollIntoView({
                                    behavior: "smooth",
                                    block: "start"
                                });
                            }
                        } else {
                            openMcCategoryPage(category);
                        }
                    });
                });
                startMpDealRotation();
        }

    function renderMcModalSidebar() {
        const rail = document.getElementById("mc-new-left-rail");
        if (!rail) return;
        const fragment = document.createDocumentFragment();

        CATEGORY_NAMES.forEach(category => {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "mc-new-rail-btn";
            button.dataset.mcRailCategory = category;
            button.dataset.category = category;
            button.textContent = category;
            button.setAttribute("aria-pressed", String(category === mcActiveModalTab));
            if (category === mcActiveModalTab) button.classList.add("active");
            fragment.appendChild(button);
        });
        rail.replaceChildren(fragment);
    }

    function renderMcModalProducts() {
        const grid = document.getElementById("mc-new-modal-grid");
        if (!grid) return;
        const products = mcFilterByGroup(mcActiveModalTab);
        if (!products.length) {
            showMcEmptyState(grid, "इस श्रेणी में अभी उत्पाद उपलब्ध नहीं हैं।");
            return;
        }

        const fragment = document.createDocumentFragment();
        products.forEach(product => fragment.appendChild(createMcProductCard(product)));
        grid.replaceChildren(fragment);
        if (typeof window.syncCategoryCartControls === "function") {
            window.syncCategoryCartControls();
        }
    }

    function renderCategoryProducts(categoryName) {
        const category = String(categoryName || CURRENT_CATEGORY).trim();
        CURRENT_CATEGORY = category;
        window.CURRENT_CATEGORY = category;
        const grid =
            document.getElementById("productsGrid") ||
            document.querySelector(".products-grid") ||
            document.getElementById("mc-new-modal-grid");
        if (!grid) return;

        const products = mcFilterByGroup(category);
        if (!products.length) {
            showMcEmptyState(grid, "Is category mein abhi koi product nahi hai.");
            return;
        }
        const fragment = document.createDocumentFragment();
        products.forEach(product => {
            fragment.appendChild(createMcProductCard(product));
        });
        grid.replaceChildren(fragment);
        if (typeof window.syncCategoryCartControls === "function") {
            window.syncCategoryCartControls();
        }
    }

    function openMcCategoryPage(categoryName) {
        const category = String(categoryName || "").trim();
        if (!CATEGORY_NAMES.includes(category)) return;
        const modal = document.getElementById("mc-new-cat-modal");
        const title = document.getElementById("mc-new-modal-title");
        if (!modal || !title) return;

        const wasOpen = !modal.hidden;
        const previousCategory = mcActiveModalTab;
        if (!wasOpen) {
            mcPreviousFocus = document.activeElement;
            mcPreviousOverflow = document.body.style.overflow;
        }
        mcActiveModalTab = category;
        CURRENT_CATEGORY = category;
        window.CURRENT_CATEGORY = category;
        title.textContent = category === "Top Deals"
            ? `MIN ${mpTopDealsPercent}% OFF`
            : category;
        modal.hidden = false;
        renderMcModalSidebar();
        renderMcModalProducts();
        if (!wasOpen) {
            document.body.style.overflow = "hidden";
            const backButton = document.getElementById("mc-new-back-btn");
            if (backButton) backButton.focus();
        }
        if (!wasOpen || previousCategory !== category) {
            window.MincartHistory.push({
                view: "category",
                category,
                page: currentPage
            });
        }
    }

    function closeMcCategoryPage(skipHistory = false) {
        const modal = document.getElementById("mc-new-cat-modal");
        if (!modal || modal.hidden) return;
        if (!skipHistory && window.MincartHistory.current().view === "category") {
            window.MincartHistory.back();
            return;
        }
        modal.hidden = true;
        document.body.style.overflow = mcPreviousOverflow;
        if (mcPreviousFocus instanceof HTMLElement) mcPreviousFocus.focus();
    }

    function selectMcModalTab(tabId) {
        openMcCategoryPage(tabId);
    }

    function selectCategory(categoryName, buttonElement) {
        const category = String(categoryName || "Groceries").trim();
        if (!CATEGORY_NAMES.includes(category)) return;
        CURRENT_CATEGORY = category;
        window.CURRENT_CATEGORY = category;
        document.querySelectorAll(
            ".category-sidebar-item, .sidebar-item, [data-category]"
        ).forEach(element => element.classList.remove("active"));
        if (buttonElement) buttonElement.classList.add("active");
        const title = document.getElementById("categoryTitle");
        if (title) title.textContent = category;
        const modal = document.getElementById("mc-new-cat-modal");
        if (modal) {
            openMcCategoryPage(category);
        } else {
            renderCategoryProducts(category);
        }
    }

    function resolveMcProduct(productOrId) {
        if (productOrId && typeof productOrId === "object") {
            return productOrId;
        }

        const productId = String(productOrId);
        return mcAllProducts.find(item =>
            String(item.product_id) === productId ||
            String(item.id) === productId
        );
    }

    function mcTriggerCartAdd(productOrId) {
        const product = resolveMcProduct(productOrId);
        if (!product) return;
        if (typeof window.addToCart === "function") {
            window.addToCart(product);
            return;
        }
        if (typeof window.showToast === "function") {
            window.showToast("Cart अभी उपलब्ध नहीं है।");
        }
    }

    function handleAddToCart(productOrId) {
        const product = resolveMcProduct(productOrId);
        if (!product) {
            if (typeof window.showToast === "function") {
                window.showToast("Product nahi mila, page refresh karein.");
            }
            return;
        }
        if (typeof window.addToCart === "function") {
            window.addToCart(product);
            if (typeof window.showToast === "function") {
                window.showToast(`${product.name} cart mein add ho gaya.`);
            }
        }
    }

    function handleBuyNow(productOrId) {
        const product = resolveMcProduct(productOrId);
        if (!product) return;
        if (typeof window.buyNow === "function") {
            window.buyNow(product);
        } else {
            handleAddToCart(product);
            if (typeof window.toggleCart === "function") window.toggleCart();
        }
    }

    function openProductDetail(productId) {
        const product = mcAllProducts.find(item =>
            String(item.product_id) === String(productId)
        );
        if (!product) return;
        if (typeof window.openQuickView === "function") {
            window.openQuickView(product.id);
        }
    }

    async function loadMpTopDealsPercent() {
        try {
            const response = await fetch("/api/store-config/", {
                credentials: "same-origin",
                headers: { Accept: "application/json" }
            });
            const contentType = response.headers.get("content-type") || "";
            if (!contentType.toLowerCase().includes("application/json")) {
                throw new Error("Store config response invalid.");
            }
            const result = await response.json();
            if (!response.ok || result.success !== true) {
                throw new Error(result.message || "Store config load nahi ho payi.");
            }
            const value = Number(
                result.settings ? result.settings.top_deals_percent : undefined
            );
            mpTopDealsPercent = Number.isFinite(value)
                ? Math.min(90, Math.max(0, value))
                : 40;
        } catch (error) {
            mpTopDealsPercent = 40;
            console.warn("Using default Top Deals percentage.", error);
        }
        const label = document.getElementById("mp-deals-off-title");
        if (label) label.textContent = `MIN ${mpTopDealsPercent}% OFF`;
        const modal = document.getElementById("mc-new-cat-modal");
        const title = document.getElementById("mc-new-modal-title");
        if (modal && !modal.hidden && title && mcActiveModalTab === "Top Deals") {
            title.textContent = `MIN ${mpTopDealsPercent}% OFF`;
        }
    }

    async function initMcNewHomeBlocks() {
        await loadMpTopDealsPercent();
        initMpDealsBento();
        try {
            const response = await fetch("/api/products/", {
                credentials: "same-origin",
                headers: { Accept: "application/json" }
            });
            const contentType = response.headers.get("content-type") || "";
            if (!contentType.toLowerCase().includes("application/json")) {
                throw new Error("Product server ने invalid response दिया.");
            }
            const result = await response.json();
            if (!response.ok || result.status !== "success" || !Array.isArray(result.products)) {
                throw new Error(result.message || "Products load नहीं हो सके.");
            }
            mcAllProducts = normalizeProducts(result.products);
            ALL_PRODUCTS = mcAllProducts;
            window.ALL_PRODUCTS = ALL_PRODUCTS;
            window.CURRENT_CATEGORY = CURRENT_CATEGORY;
            renderMcHomeSections();
            initMpDealsBento();
            if (!mcAllProducts.length && typeof window.showToast === "function") {
                window.showToast("Valid products नहीं मिले।");
            }
        } catch (error) {
            mcAllProducts = [];
            ALL_PRODUCTS = [];
            window.ALL_PRODUCTS = ALL_PRODUCTS;
            renderMcHomeSections();
            initMpDealsBento();
            if (typeof window.showToast === "function") {
                window.showToast(error.message || "Products load नहीं हो सके।");
            }
        }
    }

    window.mcEsc = mcEsc;
    window.mcSafeImg = mcSafeImg;
    window.mcFilterByGroup = mcFilterByGroup;
    window.mcBuildCardHTML = createMcProductCard;
    window.renderMcHomeSections = renderMcHomeSections;
    window.renderMcModalSidebar = renderMcModalSidebar;
    window.renderMcModalProducts = renderMcModalProducts;
    window.openMcCategoryPage = openMcCategoryPage;
    window.closeMcCategoryPage = closeMcCategoryPage;
    window.selectMcModalTab = selectMcModalTab;
    window.selectCategory = selectCategory;
    window.renderCategoryProducts = renderCategoryProducts;
    window.handleAddToCart = handleAddToCart;
    window.handleBuyNow = handleBuyNow;
    window.openProductDetail = openProductDetail;
    window.mcTriggerCartAdd = mcTriggerCartAdd;
    window.initMcNewHomeBlocks = initMcNewHomeBlocks;
    window.loadLiveProducts = initMcNewHomeBlocks;
    window.ALL_PRODUCTS = ALL_PRODUCTS;
    window.CURRENT_CATEGORY = CURRENT_CATEGORY;

    const start = () => {
        initMcNewHomeBlocks();
        document.addEventListener("keydown", event => {
            if (event.key === "Escape") closeMcCategoryPage();
        }, { once: false });
    };
    if (document.readyState === "loading") {
        window.addEventListener("DOMContentLoaded", start, { once: true });
    } else {
        start();
    }
})();
