/**
 * ELITE EATS — minimal client-side behaviour
 * - mobile nav
 * - cart stored in localStorage (server validates on checkout)
 */
(function () {
  'use strict';

  var STORAGE_KEY = 'elite_eats_cart';

  // ---------- Cart storage ----------
  function readCart() {
    try {
      var raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return [];
      var parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed.filter(isValidItem) : [];
    } catch (e) {
      return [];
    }
  }

  function isValidItem(it) {
    return it && typeof it === 'object'
      && Number.isFinite(Number(it.id)) && Number(it.id) > 0
      && typeof it.name === 'string' && it.name.length > 0
      && Number.isFinite(Number(it.price)) && Number(it.price) >= 0
      && Number.isFinite(Number(it.qty)) && Number(it.qty) > 0;
  }

  function saveCart(items) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
    syncCartCount();
  }

  function cartCount(items) {
    return (items || readCart()).reduce(function (sum, it) { return sum + (Number(it.qty) || 0); }, 0);
  }

  function syncCartCount() {
    var count = cartCount();
    var nodes = document.querySelectorAll('#cartCount, [data-cart-count]');
    nodes.forEach(function (el) {
      el.textContent = String(count);
      el.classList.toggle('is-empty', count === 0);
    });
  }

  function addToCart(item) {
    var items = readCart();
    var id = Number(item.id);
    var existing = null;
    for (var i = 0; i < items.length; i++) {
      if (Number(items[i].id) === id) { existing = items[i]; break; }
    }
    if (existing) {
      existing.qty = Math.min(20, (Number(existing.qty) || 0) + (Number(item.qty) || 1));
    } else {
      items.push({
        id: id,
        name: String(item.name || '').slice(0, 120),
        price: Number(item.price),
        image: String(item.image || '').slice(0, 500),
        qty: Math.min(20, Math.max(1, Number(item.qty) || 1))
      });
    }
    saveCart(items);
    return cartCount(items);
  }

  function updateQty(id, delta) {
    var items = readCart();
    var next = [];
    for (var i = 0; i < items.length; i++) {
      if (Number(items[i].id) === Number(id)) {
        var q = (Number(items[i].qty) || 0) + delta;
        if (q > 0) { items[i].qty = Math.min(20, q); next.push(items[i]); }
        // q <= 0 means remove
      } else {
        next.push(items[i]);
      }
    }
    saveCart(next);
    return next;
  }

  function removeItem(id) {
    var items = readCart().filter(function (it) { return Number(it.id) !== Number(id); });
    saveCart(items);
    return items;
  }

  function clearCart() {
    saveCart([]);
  }

  function money(n) {
    var num = Number(n);
    if (!isFinite(num)) num = 0;
    return '₹' + num.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  // ---------- Nav toggle ----------
  function initNav() {
    var toggle = document.getElementById('navToggle');
    var nav = document.getElementById('mainNav');
    if (!toggle || !nav) return;
    toggle.addEventListener('click', function () {
      var open = nav.classList.toggle('is-open');
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }

  // ---------- Add-to-cart buttons ----------
  function initAddButtons() {
    document.addEventListener('click', function (e) {
      var btn = e.target.closest('[data-add-to-cart]');
      if (!btn) return;
      e.preventDefault();
      var item = {
        id: btn.getAttribute('data-id'),
        name: btn.getAttribute('data-name'),
        price: btn.getAttribute('data-price'),
        image: btn.getAttribute('data-image')
      };
      addToCart(item);

      // Button feedback
      if (!btn.dataset.originalLabel) btn.dataset.originalLabel = btn.innerHTML;
      btn.classList.add('is-added');
      btn.innerHTML = '<span class="btn-icon" aria-hidden="true">&#10003;</span> Added';
      clearTimeout(btn._resetTimer);
      btn._resetTimer = setTimeout(function () {
        btn.classList.remove('is-added');
        btn.innerHTML = btn.dataset.originalLabel;
      }, 1200);
    });
  }

  // ---------- Cart page ----------
  function initCartPage() {
    var listEl = document.getElementById('cartItems');
    var summaryEl = document.getElementById('cartSummary');
    var emptyEl = document.getElementById('cartEmpty');
    var layoutEl = document.getElementById('cartLayout');
    var checkoutForm = document.getElementById('checkoutForm');
    var itemsInput = document.getElementById('itemsJsonInput');

    if (!listEl || !summaryEl) return;

    function render() {
      var items = readCart();
      syncCartCount();

      if (items.length === 0) {
        if (layoutEl) layoutEl.style.display = 'none';
        if (emptyEl) emptyEl.style.display = 'block';
        return;
      }
      if (layoutEl) layoutEl.style.display = '';
      if (emptyEl) emptyEl.style.display = 'none';

      var html = '';
      var subtotal = 0;
      for (var i = 0; i < items.length; i++) {
        var it = items[i];
        var qty = Number(it.qty) || 0;
        var price = Number(it.price) || 0;
        var line = qty * price;
        subtotal += line;
        var img = it.image ? escapeHtml(it.image) : 'https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=300';
        html += ''
          + '<div class="cart-item" data-cart-id="' + escapeHtml(String(it.id)) + '">'
          +   '<img class="cart-item-img" src="' + img + '" alt="' + escapeHtml(it.name) + '" loading="lazy" onerror="this.style.background=\'#ece4da\';this.style.display=\'block\';this.removeAttribute(\'src\');">'
          +   '<div class="cart-item-main">'
          +     '<p class="cart-item-name">' + escapeHtml(it.name) + '</p>'
          +     '<p class="cart-item-meta">' + money(price) + ' each</p>'
          +     '<div class="cart-item-controls">'
          +       '<div class="qty-control" aria-label="Quantity for ' + escapeHtml(it.name) + '">'
          +         '<button type="button" class="qty-btn" data-qty-dec="' + escapeHtml(String(it.id)) + '" aria-label="Decrease quantity">&minus;</button>'
          +         '<span class="qty-value">' + qty + '</span>'
          +         '<button type="button" class="qty-btn" data-qty-inc="' + escapeHtml(String(it.id)) + '" aria-label="Increase quantity">+</button>'
          +       '</div>'
          +       '<button type="button" class="cart-remove" data-remove="' + escapeHtml(String(it.id)) + '">Remove</button>'
          +     '</div>'
          +   '</div>'
          +   '<div class="cart-line-total">' + money(line) + '</div>'
          + '</div>';
      }
      listEl.innerHTML = html;

      summaryEl.innerHTML = ''
        + '<div class="summary-row"><span>Items</span><strong>' + cartCount(items) + '</strong></div>'
        + '<div class="summary-row"><span>Subtotal</span><strong>' + money(subtotal) + '</strong></div>'
        + '<div class="summary-row"><span>Delivery</span><strong style="color:#4f7a57;">Free</strong></div>'
        + '<div class="summary-divider"></div>'
        + '<div class="summary-row total"><span>Total</span><strong>' + money(subtotal) + '</strong></div>'
        + '<p class="summary-note">Prices are shown in INR. Your order total is confirmed by the kitchen when you place the order.</p>';
    }

    listEl.addEventListener('click', function (e) {
      var dec = e.target.closest('[data-qty-dec]');
      var inc = e.target.closest('[data-qty-inc]');
      var rem = e.target.closest('[data-remove]');
      if (dec) { updateQty(dec.getAttribute('data-qty-dec'), -1); render(); }
      else if (inc) { updateQty(inc.getAttribute('data-qty-inc'), 1); render(); }
      else if (rem) { removeItem(rem.getAttribute('data-remove')); render(); }
    });

    if (checkoutForm) {
      checkoutForm.addEventListener('submit', function (e) {
        var items = readCart();
        if (!items.length) {
          e.preventDefault();
          alert('Your cart is empty. Add some items before checking out.');
          return;
        }
        // Only send id and qty; server re-prices from DB.
        var payload = items.map(function (it) { return { id: Number(it.id), qty: Number(it.qty) }; });
        if (itemsInput) itemsInput.value = JSON.stringify(payload);
      });
    }

    render();
  }

  // ---------- Clear cart on successful order ----------
  function initOrderSuccess() {
    var marker = document.querySelector('[data-clear-cart]');
    if (marker) clearCart();
  }

  // ---------- Boot ----------
  function boot() {
    syncCartCount();
    initNav();
    initAddButtons();
    initCartPage();
    initOrderSuccess();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  // expose small API for inline use if needed
  window.EliteEats = { addToCart: addToCart, readCart: readCart, clearCart: clearCart };
})();
