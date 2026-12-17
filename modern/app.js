(() => {
  "use strict";

  const root = document.documentElement;
  const themeToggle = document.querySelector(".theme-toggle");
  const searchInput = document.querySelector("#site-search");
  const searchResults = document.querySelector("#search-results");
  const menuButton = document.querySelector(".mobile-menu-button");
  const sidebar = document.querySelector("#site-sidebar");
  const scrim = document.querySelector("[data-close-menu]");
  const indexUrl = root.dataset.searchIndex;
  const sidebarModules = [...document.querySelectorAll(".sidebar-module[data-module]")];
  const sidebarStateKey = "studiotips-sidebar-open";

  const normalize = (value) => value
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLocaleLowerCase();

  function setTheme(theme, persist) {
    root.dataset.theme = theme;
    if (persist) {
      try {
        localStorage.setItem("studiotips-theme", theme);
      } catch (_error) {
        // The current page still changes theme when storage is unavailable.
      }
    }
  }

  const savedTheme = (() => {
    try {
      return localStorage.getItem("studiotips-theme");
    } catch (_error) {
      return null;
    }
  })();
  if (savedTheme === "light" || savedTheme === "dark") setTheme(savedTheme, false);

  let savedSidebarState = null;
  try {
    const stored = sessionStorage.getItem(sidebarStateKey);
    if (stored !== null) {
      const modules = JSON.parse(stored);
      if (Array.isArray(modules) && modules.every((module) => typeof module === "string")) {
        savedSidebarState = new Set(modules);
      }
    }
  } catch (error) {
    console.warn("Could not restore the table-of-contents state.", error);
  }

  if (savedSidebarState) {
    for (const module of sidebarModules) {
      module.open = savedSidebarState.has(module.dataset.module);
    }
  }

  function saveSidebarState() {
    try {
      const openModules = sidebarModules
        .filter((module) => module.open)
        .map((module) => module.dataset.module);
      sessionStorage.setItem(sidebarStateKey, JSON.stringify(openModules));
    } catch (error) {
      console.warn("Could not save the table-of-contents state.", error);
    }
  }

  for (const module of sidebarModules) {
    module.addEventListener("toggle", saveSidebarState);
  }

  themeToggle?.addEventListener("click", () => {
    const currentlyDark = root.dataset.theme
      ? root.dataset.theme === "dark"
      : window.matchMedia("(prefers-color-scheme: dark)").matches;
    setTheme(currentlyDark ? "light" : "dark", true);
  });

  function closeMenu() {
    document.body.classList.remove("menu-open");
    menuButton?.setAttribute("aria-expanded", "false");
    if (scrim) scrim.hidden = true;
  }

  menuButton?.addEventListener("click", () => {
    const open = !document.body.classList.contains("menu-open");
    document.body.classList.toggle("menu-open", open);
    menuButton.setAttribute("aria-expanded", String(open));
    if (scrim) scrim.hidden = !open;
  });
  scrim?.addEventListener("click", closeMenu);
  sidebar?.addEventListener("click", (event) => {
    if (event.target.closest("a")) closeMenu();
  });

  function addCopyButtons() {
    for (const pre of document.querySelectorAll(".doc-content pre")) {
      const code = pre.querySelector("code") || pre;
      const button = document.createElement("button");
      button.className = "copy-code";
      button.type = "button";
      button.textContent = "Copy";
      button.setAttribute("aria-label", "Copy code");
      button.addEventListener("click", async () => {
        const content = code.innerText;
        try {
          if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(content);
          } else {
            const temporary = document.createElement("textarea");
            temporary.value = content;
            temporary.setAttribute("readonly", "");
            temporary.style.position = "fixed";
            temporary.style.opacity = "0";
            document.body.append(temporary);
            temporary.select();
            const copied = document.execCommand("copy");
            temporary.remove();
            if (!copied) throw new Error("Clipboard is unavailable.");
          }
          button.textContent = "Copied";
          window.setTimeout(() => { button.textContent = "Copy"; }, 1400);
        } catch (_error) {
          button.textContent = "Copy failed";
          window.setTimeout(() => { button.textContent = "Copy"; }, 1600);
        }
      });
      pre.append(button);
    }
  }

  function observeOutline() {
    const links = [...document.querySelectorAll(".page-outline a")];
    if (!links.length || !("IntersectionObserver" in window)) return;
    const byId = new Map(links.map((link) => [decodeURIComponent(link.hash.slice(1)), link]));
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        const link = byId.get(entry.target.id);
        if (!link) continue;
        if (entry.isIntersecting) {
          for (const item of links) item.removeAttribute("aria-current");
          link.setAttribute("aria-current", "location");
        }
      }
    }, { rootMargin: "-15% 0px -75% 0px" });
    for (const id of byId.keys()) {
      const heading = document.getElementById(id);
      if (heading) observer.observe(heading);
    }
  }

  function queryTerms(query) {
    return normalize(query).match(/[$#@%]?[\p{L}\p{N}_]+|[^\s\p{L}\p{N}_]/gu) || [];
  }

  function pageScore(page, query, terms) {
    const title = normalize(page.title);
    const module = normalize(page.module);
    const headings = page.headings.map((item) => normalize(item.text));
    const content = normalize(page.text);
    let score = 0;
    const phrase = normalize(query).trim();
    if (title.includes(phrase)) score += 160;
    if (module.includes(phrase)) score += 130;
    if (headings.some((heading) => heading.includes(phrase))) score += 105;
    for (const term of terms) {
      if (title.includes(term)) score += 36;
      if (module.includes(term)) score += 30;
      if (headings.some((heading) => heading.includes(term))) score += 22;
      if (content.includes(term)) score += 2;
    }
    if (phrase && content.includes(phrase)) score += 5;
    return score;
  }

  function normalizedMap(text) {
    let normalized = "";
    const offsets = [];
    let originalOffset = 0;
    for (const character of text) {
      const clean = normalize(character);
      normalized += clean;
      for (let index = 0; index < clean.length; index += 1) offsets.push(originalOffset);
      originalOffset += character.length;
    }
    return { normalized, offsets };
  }

  function appendHighlightedSnippet(container, text, query) {
    const { normalized, offsets } = normalizedMap(text);
    const terms = queryTerms(query).sort((a, b) => b.length - a.length);
    const normalizedQuery = normalize(query).trim();
    const found = normalizedQuery ? normalized.indexOf(normalizedQuery) : -1;
    let originalStart = found >= 0 ? offsets[found] : 0;
    let originalEnd = found >= 0
      ? (offsets[found + normalizedQuery.length] ?? text.length)
      : Math.min(text.length, 100);
    if (found >= 0) {
      originalStart = Math.max(0, originalStart - 65);
      originalEnd = Math.min(text.length, originalEnd + 90);
    } else {
      originalEnd = Math.min(text.length, originalStart + 155);
    }
    if (originalStart > 0) container.append(document.createTextNode("..."));

    const windowText = text.slice(originalStart, originalEnd);
    const mapped = normalizedMap(windowText);
    const ranges = [];
    for (const term of terms) {
      const needle = normalize(term);
      if (!needle) continue;
      let position = 0;
      while ((position = mapped.normalized.indexOf(needle, position)) !== -1) {
        const start = mapped.offsets[position];
        const last = position + needle.length - 1;
        const end = last + 1 < mapped.offsets.length
          ? mapped.offsets[last + 1]
          : windowText.length;
        ranges.push([start, end]);
        position += needle.length;
      }
    }
    ranges.sort((left, right) => left[0] - right[0] || right[1] - left[1]);
    let cursor = 0;
    for (const [start, end] of ranges) {
      if (start < cursor) continue;
      container.append(document.createTextNode(windowText.slice(cursor, start)));
      const mark = document.createElement("mark");
      mark.textContent = windowText.slice(start, end);
      container.append(mark);
      cursor = end;
    }
    container.append(document.createTextNode(windowText.slice(cursor)));
    if (originalEnd < text.length) container.append(document.createTextNode("..."));
  }

  function renderResults(items, query) {
    searchResults.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "search-empty";
      empty.textContent = "No matching pages.";
      searchResults.append(empty);
      searchResults.hidden = false;
      return;
    }
    for (const page of items.slice(0, 14)) {
      const link = document.createElement("a");
      link.className = "search-result";
      link.role = "option";
      link.href = `${root.dataset.siteRoot}${page.path}`;
      const title = document.createElement("span");
      title.className = "search-result-title";
      title.textContent = page.title;
      const path = document.createElement("span");
      path.className = "search-result-path";
      path.textContent = `${page.module} / ${page.path}`;
      const snippet = document.createElement("span");
      snippet.className = "search-result-snippet";
      const heading = page.headings.find((item) => normalize(item.text).includes(normalize(query)));
      appendHighlightedSnippet(snippet, heading ? heading.text : page.text, query);
      link.append(title, path, snippet);
      searchResults.append(link);
    }
    searchResults.hidden = false;
  }

  let pagesPromise;
  async function loadPages() {
    if (!pagesPromise) {
      pagesPromise = fetch(indexUrl)
        .then((response) => {
          if (!response.ok) throw new Error(`Search index request failed: ${response.status}`);
          return response.json();
        })
        .then((data) => data.pages);
    }
    return pagesPromise;
  }

  let searchSequence = 0;
  async function runSearch(query) {
    const sequence = ++searchSequence;
    if (!query.trim()) {
      searchResults.hidden = true;
      searchResults.replaceChildren();
      return;
    }
    try {
      const pages = await loadPages();
      if (sequence !== searchSequence) return;
      const terms = queryTerms(query);
      const results = pages
        .map((page) => ({ page, score: pageScore(page, query, terms) }))
        .filter((item) => item.score > 0)
        .sort((a, b) => b.score - a.score || a.page.title.localeCompare(b.page.title))
        .map((item) => item.page);
      renderResults(results, query);
    } catch (_error) {
      searchResults.replaceChildren();
      const message = document.createElement("div");
      message.className = "search-empty";
      message.textContent = "Search index could not be loaded.";
      searchResults.append(message);
      searchResults.hidden = false;
    }
  }

  if (searchInput && searchResults) {
    document.querySelector(".search-form")?.addEventListener("submit", (event) => {
      event.preventDefault();
    });
    searchInput.addEventListener("input", () => runSearch(searchInput.value));
    searchInput.addEventListener("focus", () => {
      if (searchInput.value.trim()) runSearch(searchInput.value);
    });
    document.addEventListener("click", (event) => {
      if (!event.target.closest(".search-form") && !event.target.closest("#search-results")) {
        searchResults.hidden = true;
      }
    });
    document.addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        searchInput.focus();
        searchInput.select();
      }
      if (event.key === "Escape") {
        searchResults.hidden = true;
        searchInput.blur();
        closeMenu();
      }
    });
    searchInput.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        searchResults.querySelector(".search-result")?.focus();
      }
    });
  }

  addCopyButtons();
  observeOutline();
})();
