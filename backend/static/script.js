let cartCount = 0;

// Add to Cart function
function addToCart(button) {
    cartCount++;
    document.getElementById('cartCount').innerText = cartCount;

    button.innerText = "Added ✓";
    button.style.backgroundColor = "#0c831f";
    button.style.color = "#fff";

    setTimeout(() => {
        button.innerText = "+ Add";
        button.style.backgroundColor = "#f0faf2";
        button.style.color = "#0c831f";
    }, 800);
}

// Live Search Filter
document.getElementById('searchInput').addEventListener('input', function () {
    const query = this.value.toLowerCase();
    const cards = document.querySelectorAll('.product-card');

    cards.forEach(card => {
        const name = card.querySelector('.product-name').innerText.toLowerCase();
        card.style.display = name.includes(query) ? 'flex' : 'none';
    });
});

// Category Filter
function filterCategory(category, clickedBtn) {
    document.querySelectorAll('.cat-btn').forEach(btn => btn.classList.remove('active'));
    clickedBtn.classList.add('active');

    const cards = document.querySelectorAll('.product-card');
    cards.forEach(card => {
        if (category === 'all' || card.getAttribute('data-category') === category) {
            card.style.display = 'flex';
        } else {
            card.style.display = 'none';
        }
    });
}