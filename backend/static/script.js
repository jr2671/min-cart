const API_BASE_URL = "http://127.0.0.1:8000";
let orderPollingInterval = null;
let ordersFetchPending = false;

(function () {
    let cartCount = 0;

    function addToCart(button) {
        cartCount++;
        const cartCountEl = document.getElementById("cartCount");
        if (cartCountEl) cartCountEl.innerText = cartCount;

        button.innerText = "Added ✓";
        button.style.backgroundColor = "#0c831f";
        button.style.color = "#fff";

        setTimeout(() => {
            button.innerText = "+ Add";
            button.style.backgroundColor = "#f0faf2";
            button.style.color = "#0c831f";
        }, 800);
    }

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
        clickedBtn.classList.add("active");

        document.querySelectorAll(".product-card").forEach(card => {
            card.style.display = category === "all" || card.getAttribute("data-category") === category
                ? "flex"
                : "none";
        });
    }

    if (typeof window.addToCart !== "function") window.addToCart = addToCart;
    if (typeof window.filterCategory !== "function") window.filterCategory = filterCategory;
})();

async function submitFinalOrder(event) {
    return window.placeOrder(event);
}

window.openLoginModal = function () {
    const modal = document.getElementById("loginModal");
    const phoneInput = document.getElementById("loginPhone");
    if (!modal) return;

    let savedUser = null;
    let savedPhone = "";
    try {
        savedUser = JSON.parse(localStorage.getItem("mincard_user") || "null");
        savedPhone = localStorage.getItem("mp_phone") || "";
    } catch (error) {
        console.warn("Could not read Min-Card profile.", error);
    }
    modal.style.display = "flex";
    if (phoneInput) phoneInput.value = savedUser?.phone || savedPhone;
    const nameInput = document.getElementById("loginName");
    const addressInput = document.getElementById("loginAddress");
    if (nameInput && savedUser?.name) nameInput.value = savedUser.name;
    if (addressInput && savedUser?.house_address) addressInput.value = savedUser.house_address;
    document.getElementById("loginPin")?.focus();
};

window.openMyOrdersModal = function () {
    let session = null;
    try {
        session = JSON.parse(localStorage.getItem("mincard_user") || "null");
    } catch (error) {
        console.warn("Could not read Min-Card session.", error);
    }
    if (!session?.auth_token) {
        window.openLoginModal();
        return;
    }

    const modal = document.getElementById("myOrdersModal");
    if (!modal) return;
    modal.style.display = "flex";
    window.fetchMyOrders();
    if (orderPollingInterval) clearInterval(orderPollingInterval);
    orderPollingInterval = setInterval(window.fetchMyOrders, 15000);
};

window.closeLoginModal = function () {
    const modal = document.getElementById("loginModal");
    if (modal) modal.style.display = "none";
    const pinInput = document.getElementById("loginPin");
    if (pinInput) pinInput.value = "";
};

window.closeMyOrdersModal = function () {
    const modal = document.getElementById("myOrdersModal");
    if (modal) modal.style.display = "none";
    if (orderPollingInterval) {
        clearInterval(orderPollingInterval);
        orderPollingInterval = null;
    }
};

window.submitCustomerLogin = async function () {
    const phone = document.getElementById("loginPhone").value.trim();
    const pin = document.getElementById("loginPin").value.trim();
    const message = document.getElementById("loginMessage");
    const button = document.getElementById("loginSubmitBtn");

    document.getElementById("mincard-login-phone").value = phone;
    document.getElementById("mincard-login-pin").value = pin;
    document.getElementById("mincard-login-name").value = document.getElementById("loginName").value.trim();
    document.getElementById("mincard-login-address").value = document.getElementById("loginAddress").value.trim();
    if (message) message.textContent = "";
    if (button) button.disabled = true;

    try {
        const loggedIn = await window.customerLogin();
        if (loggedIn) {
            window.closeLoginModal();
            window.openMyOrdersModal();
        }
    } catch (error) {
        if (message) message.textContent = error.message || "Min-Card login failed.";
    } finally {
        if (button) button.disabled = false;
    }
};

window.fetchMyOrders = async function () {
    if (ordersFetchPending || typeof window.loadMyOrders !== "function") return;
    ordersFetchPending = true;
    try {
        await window.loadMyOrders();
        const session = JSON.parse(localStorage.getItem("mincard_user") || "null");
        if (!session?.auth_token) {
            window.closeMyOrdersModal();
        }
    } catch (error) {
        console.warn("Could not refresh Min-Card orders.", error);
    } finally {
        ordersFetchPending = false;
    }
};

window.logoutCustomer = function () {
    if (typeof window.logoutMincard === "function") {
        window.logoutMincard();
    }
    window.closeMyOrdersModal();
    window.applySavedCustomerProfile();
};

window.applySavedCustomerProfile = function () {
    let user = null;
    try {
        user = JSON.parse(localStorage.getItem("mincard_user") || "null");
    } catch (error) {
        console.warn("Could not read saved Min-Card session.", error);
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
