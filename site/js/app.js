/* AI News Radar — front end. Plain JavaScript, no frameworks, no build step.
 * Loads data/items.json and data/status.json (both static files) and renders the list. */
(function () {
  "use strict";

  var PAGE_SIZE = 30;      // cards added per "Load more" (divides evenly into 2 and 3 columns)
  var root = document.documentElement;

  // ------------------------------------------------------------ helpers
  function $(id) { return document.getElementById(id); }

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (k === "text") node.textContent = attrs[k];
        else if (k === "html") node.innerHTML = attrs[k];
        else if (k === "className") node.className = attrs[k];
        else node.setAttribute(k, attrs[k]);
      });
    }
    (children || []).forEach(function (c) { if (c) node.appendChild(c); });
    return node;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  // "Company Blog" -> "cat cat-company-blog" (colour classes defined in style.css)
  function catClass(category) {
    return "cat cat-" + String(category || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  }

  function escapeRegex(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }

  function relativeTime(iso) {
    var then = new Date(iso).getTime();
    if (isNaN(then)) return "";
    var secs = Math.max(0, (Date.now() - then) / 1000);
    if (secs < 60) return "just now";
    var mins = Math.floor(secs / 60);
    if (mins < 60) return mins + "m ago";
    var hours = Math.floor(mins / 60);
    if (hours < 24) return hours + "h ago";
    var days = Math.floor(hours / 24);
    if (days < 7) return days + "d ago";
    return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: days > 300 ? "numeric" : undefined });
  }

  function minutesAgoText(iso) {
    var mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
    if (isNaN(mins)) return "";
    if (mins < 1) return "just now";
    if (mins < 60) return mins + (mins === 1 ? " minute ago" : " minutes ago");
    var hours = Math.round(mins / 60);
    if (hours < 48) return hours + (hours === 1 ? " hour ago" : " hours ago");
    return Math.round(hours / 24) + " days ago";
  }

  function safeUrl(url) { return /^https?:\/\//i.test(url) ? url : "#"; }

  function getJson(path) {
    return fetch(path, { cache: "no-cache" }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }

  // ------------------------------------------------------------ theme
  function effectiveTheme() {
    if (root.dataset.theme) return root.dataset.theme;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  function setupTheme() {
    var btn = $("theme-toggle");
    if (!btn) return;
    function label() {
      var next = effectiveTheme() === "dark" ? "light" : "dark";
      btn.setAttribute("aria-label", "Switch to " + next + " theme");
      btn.title = "Switch to " + next + " theme";
    }
    btn.addEventListener("click", function () {
      var next = effectiveTheme() === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      try { localStorage.setItem("theme", next); } catch (e) { /* private mode */ }
      label();
    });
    label();
  }

  // ------------------------------------------------------------ "last updated"
  var lastRun = null;

  function showUpdated() {
    var bar = $("last-updated");
    var foot = $("footer-updated");
    if (!lastRun) return;
    var text = "Last updated " + minutesAgoText(lastRun);
    if (bar) {
      bar.textContent = text;
      bar.classList.toggle("stale", Date.now() - new Date(lastRun).getTime() > 3 * 3600 * 1000);
      bar.title = new Date(lastRun).toLocaleString();
    }
    if (foot) foot.textContent = text + ".";
  }

  function loadStatus() {
    return getJson("data/status.json").then(function (s) {
      lastRun = s.last_run;
      showUpdated();
      return s;
    }).catch(function () { return null; });
  }

  // ------------------------------------------------------------ visitor count
  // Abacus keeps one number for us: /hit adds one and returns it, /get only reads it.
  var COUNTER = "https://abacus.jasoncameron.dev/";
  var COUNTER_KEY = "/siliconscoop.github.io/visitors";
  var LIVE_HOST = "siliconscoop.github.io";

  function setupVisitors() {
    var badge = $("visitors");
    if (!badge) return;
    var isNew = false;
    try { isNew = location.hostname === LIVE_HOST && !localStorage.getItem("counted"); } catch (e) { /* private mode: just read */ }
    fetch(COUNTER + (isNew ? "hit" : "get") + COUNTER_KEY, { referrerPolicy: "no-referrer" }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then(function (d) {
      if (typeof d.value !== "number") return;
      if (isNew) { try { localStorage.setItem("counted", "1"); } catch (e) { /* ignore */ } }
      $("visitor-label").textContent = d.value === 1 ? "visitor" : "visitors";
      badge.hidden = false;
      countUp($("visitor-count"), d.value);
    }).catch(function () { /* the badge simply stays hidden */ });
  }

  function countUp(node, total) {
    var start = null;
    node.textContent = total.toLocaleString();
    if (total < 20 || document.hidden) return;  // nothing worth animating
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    function step(t) {
      if (start === null) start = t;
      var p = Math.min(1, (t - start) / 900);
      node.textContent = Math.round(total * (1 - Math.pow(1 - p, 3))).toLocaleString();
      if (p < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  // ------------------------------------------------------------ news list
  var allItems = [];
  var filtered = [];
  var shown = 0;
  var state = { q: "", cat: "", source: "", topic: "" };

  function readUrl() {
    var p = new URLSearchParams(location.search);
    state.q = p.get("q") || "";
    state.cat = p.get("category") || "";
    state.source = p.get("source") || "";
    state.topic = p.get("topic") || "";
  }

  function writeUrl() {
    var p = new URLSearchParams();
    if (state.q) p.set("q", state.q);
    if (state.cat) p.set("category", state.cat);
    if (state.source) p.set("source", state.source);
    if (state.topic) p.set("topic", state.topic);
    var qs = p.toString();
    history.replaceState(null, "", location.pathname + (qs ? "?" + qs : ""));
  }

  function countBy(list, fn) {
    var m = {};
    list.forEach(function (it) { [].concat(fn(it) || []).forEach(function (k) { m[k] = (m[k] || 0) + 1; }); });
    return m;
  }

  function buildChips(container, values, current, onPick, allLabel, classFn) {
    container.innerHTML = "";
    var opts = allLabel ? [{ value: "", label: allLabel }] : [];
    values.forEach(function (v) { opts.push({ value: v, label: v }); });
    opts.forEach(function (o) {
      var cls = "chip" + (classFn && o.value ? " " + classFn(o.value) : "");
      var b = el("button", { type: "button", className: cls, "aria-pressed": String(o.value === current), text: o.label });
      b.dataset.value = o.value;
      b.addEventListener("click", function () { onPick(o.value); });
      container.appendChild(b);
    });
  }

  function syncChips() {
    [["category-chips", state.cat], ["topic-chips", state.topic]].forEach(function (pair) {
      var c = $(pair[0]);
      if (!c) return;
      Array.prototype.forEach.call(c.children, function (b) {
        b.setAttribute("aria-pressed", String(b.dataset.value === pair[1]));
      });
    });
    var sel = $("source-select");
    if (sel) sel.value = state.source;
    var search = $("search");
    if (search && search.value !== state.q) search.value = state.q;
  }

  function buildControls() {
    var CATEGORY_ORDER = ["News", "Research", "Company Blog", "India", "Tools", "Policy", "Newsletter"];
    var cats = Object.keys(countBy(allItems, function (i) { return i.category; }));
    cats.sort(function (a, b) {
      var ia = CATEGORY_ORDER.indexOf(a), ib = CATEGORY_ORDER.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
    });
    buildChips($("category-chips"), cats, state.cat, function (v) { state.cat = v; update(); }, "All", catClass);

    var topicCounts = countBy(allItems, function (i) { return i.topics; });
    var topics = Object.keys(topicCounts).sort(function (a, b) { return topicCounts[b] - topicCounts[a] || a.localeCompare(b); });
    buildChips($("topic-chips"), topics, state.topic, function (v) {
      state.topic = state.topic === v ? "" : v; update();
    });

    var sel = $("source-select");
    var sources = Object.keys(countBy(allItems, function (i) { return i.source; })).sort(function (a, b) {
      return a.toLowerCase().localeCompare(b.toLowerCase());
    });
    sources.forEach(function (s) { sel.appendChild(el("option", { value: s, text: s })); });
    sel.addEventListener("change", function () { state.source = sel.value; update(); });

    var search = $("search");
    search.value = state.q;
    var timer = null;
    search.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () { state.q = search.value.trim(); update(); }, 120);
    });
    search.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && search.value) { search.value = ""; state.q = ""; update(); }
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "/" && document.activeElement !== search && !/input|select|textarea/i.test(document.activeElement.tagName)) {
        e.preventDefault(); search.focus();
      }
    });
    $("load-more").addEventListener("click", function () { renderMore(); });
  }

  function applyFilters() {
    var terms = state.q.toLowerCase().split(/\s+/).filter(Boolean);
    filtered = allItems.filter(function (it) {
      if (state.cat && it.category !== state.cat) return false;
      if (state.source && it.source !== state.source) return false;
      if (state.topic && (it.topics || []).indexOf(state.topic) < 0) return false;
      if (terms.length) {
        var hay = it._hay || (it._hay = (it.title + " " + it.excerpt + " " + it.source + " " + (it.topics || []).join(" ")).toLowerCase());
        for (var i = 0; i < terms.length; i++) if (hay.indexOf(terms[i]) < 0) return false;
      }
      return true;
    });
  }

  function highlight(text) {
    var terms = state.q.split(/\s+/).filter(function (t) { return t.length > 1; });
    if (!terms.length) return escapeHtml(text);
    // Split the raw text on the search terms, then escape each piece (so entities are never broken).
    var re = new RegExp("(" + terms.map(escapeRegex).join("|") + ")", "gi");
    return String(text).split(re).map(function (part, i) {
      return i % 2 ? "<mark>" + escapeHtml(part) + "</mark>" : escapeHtml(part);
    }).join("");
  }

  // A picture used by several stories is a site logo or stock banner, not a picture of the news.
  var imageUses = {};

  function renderPicture(it, featured) {
    var link = el("a", { className: "thumb", href: safeUrl(it.url), target: "_blank", rel: "noopener noreferrer", tabindex: "-1", "aria-hidden": "true" });
    function showTile() {
      link.classList.add("tile");
      link.textContent = it.source;
    }
    if (it.image && /^https:\/\//i.test(it.image) && imageUses[it.image] < 5) {
      var img = el("img", { alt: "", decoding: "async", loading: featured ? "eager" : "lazy", referrerpolicy: "no-referrer" });
      img.addEventListener("error", showTile);
      img.src = it.image;
      link.appendChild(img);
    } else showTile();
    return link;
  }

  function renderItem(it, featured) {
    var time = el("time", { datetime: it.published, title: new Date(it.published).toLocaleString(), text: relativeTime(it.published) });
    var badge = el("button", { type: "button", className: "badge", title: "Show only " + it.source, text: it.source });
    badge.addEventListener("click", function () { state.source = it.source; update(); window.scrollTo({ top: 0 }); });
    var meta = el("div", { className: "item-meta" }, [
      featured ? el("span", { className: "featured-label", text: "Latest" }) : null,
      badge, el("span", { className: "visually-hidden", text: it.category }), time]);
    var link = el("a", { href: safeUrl(it.url), target: "_blank", rel: "noopener noreferrer", html: highlight(it.title) });
    var title = el("h2", { className: "item-title" }, [link]);
    var children = [title, meta];
    if (featured && it.excerpt) children.push(el("p", { className: "excerpt", html: highlight(it.excerpt) }));
    return el("li", { className: "item " + catClass(it.category) + (featured ? " featured" : "") }, [renderPicture(it, featured), el("article", null, children)]);
  }

  function renderMore() {
    var list = $("feed");
    var frag = document.createDocumentFragment();
    var start = shown;
    var count = start === 0 ? PAGE_SIZE + 1 : PAGE_SIZE;  // +1 for the big "Latest" card
    filtered.slice(shown, shown + count).forEach(function (it, i) { frag.appendChild(renderItem(it, start === 0 && i === 0)); });
    list.appendChild(frag);
    shown = Math.min(filtered.length, shown + count);
    var more = $("load-more");
    more.hidden = shown >= filtered.length;
    more.textContent = "Load more (" + (filtered.length - shown) + " left)";
  }

  function hasFilters() { return !!(state.q || state.cat || state.source || state.topic); }

  function clearFilters() {
    state = { q: "", cat: "", source: "", topic: "" };
    $("search").value = "";
    update();
  }

  function update() {
    // Pick up anything typed in the search box that the debounce hasn't applied yet.
    state.q = $("search").value.trim();
    applyFilters();
    writeUrl();
    syncChips();
    $("feed").innerHTML = "";
    shown = 0;
    var empty = $("empty");
    var count = $("result-count");
    if (!filtered.length) {
      empty.hidden = false;
      empty.innerHTML = "";
      empty.appendChild(el("h2", { text: hasFilters() ? "No headlines match your filters" : "No headlines yet" }));
      empty.appendChild(el("p", { text: hasFilters() ? "Try a different search word, or clear the filters." : "The first update may still be running. Check back in a few minutes." }));
      if (hasFilters()) {
        var b = el("button", { type: "button", className: "btn", text: "Clear filters" });
        b.addEventListener("click", clearFilters);
        empty.appendChild(b);
      }
      count.textContent = "";
      $("load-more").hidden = true;
      return;
    }
    empty.hidden = true;
    count.textContent = hasFilters()
      ? filtered.length + " of " + allItems.length + " headlines"
      : allItems.length + " headlines from the last " + daysSpan() + " days";
    renderMore();
  }

  function daysSpan() {
    if (!allItems.length) return 0;
    var oldest = new Date(allItems[allItems.length - 1].published).getTime();
    return Math.max(1, Math.ceil((Date.now() - oldest) / 86400000));
  }

  function showSkeleton() {
    var list = $("feed");
    for (var i = 0; i < 6; i++) list.appendChild(el("li", { className: "skeleton", "aria-hidden": "true" }));
  }

  function showError() {
    $("feed").innerHTML = "";
    var empty = $("empty");
    empty.hidden = false;
    empty.innerHTML = "";
    empty.appendChild(el("h2", { text: "Couldn't load the headlines" }));
    empty.appendChild(el("p", { text: "Please check your connection and try again." }));
    var b = el("button", { type: "button", className: "btn", text: "Try again" });
    b.addEventListener("click", function () { location.reload(); });
    empty.appendChild(b);
    var bar = $("last-updated");
    if (bar && !lastRun) { bar.textContent = "Headlines unavailable"; bar.classList.add("error"); }
  }

  function initFeed() {
    readUrl();
    showSkeleton();
    getJson("data/items.json").then(function (items) {
      allItems = Array.isArray(items) ? items : [];
      imageUses = countBy(allItems, function (i) { return i.image; });
      $("feed").innerHTML = "";
      buildControls();
      update();
      // Refresh "2h ago" style times every minute.
      setInterval(function () {
        Array.prototype.forEach.call(document.querySelectorAll(".item time"), function (t) {
          t.textContent = relativeTime(t.getAttribute("datetime"));
        });
      }, 60000);
    }).catch(showError);
  }

  // ------------------------------------------------------------ start
  setupTheme();
  loadStatus();
  setupVisitors();
  setInterval(showUpdated, 30000);
  if ($("feed")) initFeed();
})();
