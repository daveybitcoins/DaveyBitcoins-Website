/* eslint-disable */
/* Generated from js/app.js by scripts/sync-risk-assets.mjs. */
(function () {
    "use strict";

    let DATA = null;
    let sortState = {}; // { tabId: { col: string, asc: boolean } }
    let filterState = {}; // { tabId: { search: "", selectedTickers: [], filters: { key: value } } }
    let tabRegistry = {}; // { tabId: { data, tableId, renderRowFn } }

    // === URL STATE ===
    function syncURL() {
        var params = new URLSearchParams();
        // Active tab
        var activeTab = document.querySelector(".tab.active");
        if (activeTab && activeTab.dataset.tab !== "dashboard") {
            params.set("tab", activeTab.dataset.tab);
        }
        // Per-tab state: only persist for the active tab
        var tabId = activeTab ? activeTab.dataset.tab : null;
        if (tabId && filterState[tabId]) {
            var st = filterState[tabId];
            if (st.selectedTickers && st.selectedTickers.length > 0) {
                params.set("tickers", st.selectedTickers.join(","));
            }
            if (st.search) {
                params.set("q", st.search);
            }
            Object.entries(st.filters || {}).forEach(function(entry) {
                var key = entry[0], val = entry[1];
                if (Array.isArray(val) && val.length > 0) {
                    params.set("f_" + key, val.join(","));
                }
            });
        }
        if (tabId && sortState[tabId]) {
            var ss = sortState[tabId];
            params.set("sort", ss.col);
            params.set("asc", ss.asc ? "1" : "0");
        }
        var qs = params.toString();
        var url = window.location.pathname + (qs ? "?" + qs : "");
        history.replaceState(null, "", url);
    }

    function restoreFromURL() {
        var params = new URLSearchParams(window.location.search);
        // Restore active tab
        var tab = params.get("tab");
        if (tab) {
            var tabBtn = Array.from(document.querySelectorAll(".tab")).find(btn => btn.dataset.tab === tab);
            if (tabBtn) {
                document.querySelectorAll(".tab").forEach(function(b) { b.classList.remove("active"); });
                document.querySelectorAll(".tab-content").forEach(function(s) { s.classList.remove("active"); });
                tabBtn.classList.add("active");
                var tabContent = document.getElementById("tab-" + tab);
                if (tabContent) tabContent.classList.add("active");
            }
        }
        var tabId = tab || "dashboard";
        // Restore tickers
        var tickers = params.get("tickers");
        if (tickers && filterState[tabId]) {
            filterState[tabId].selectedTickers = tickers.split(",").map(function(t) { return t.trim().toUpperCase(); }).filter(Boolean);
            renderChips(tabId);
        }
        // Restore search
        var q = params.get("q");
        if (q && filterState[tabId]) {
            filterState[tabId].search = q;
            var input = document.querySelector('.search-input[data-tab-id="' + tabId + '"]');
            if (input) input.value = q;
        }
        // Restore multi-select filters
        if (filterState[tabId]) {
            params.forEach(function(val, key) {
                if (key.startsWith("f_")) {
                    var filterKey = key.slice(2);
                    var values = val.split(",");
                    filterState[tabId].filters[filterKey] = values;
                    // Check the corresponding checkboxes
                    document.querySelectorAll('.multi-select[data-tab-id="' + tabId + '"][data-key="' + filterKey + '"] input[type="checkbox"]').forEach(function(cb) {
                        cb.checked = values.includes(cb.value);
                    });
                    // Update badge
                    var ms = document.querySelector('.multi-select[data-tab-id="' + tabId + '"][data-key="' + filterKey + '"]');
                    if (ms) {
                        var badge = ms.querySelector(".multi-select-badge");
                        if (badge) { badge.textContent = values.length; badge.style.display = ""; }
                    }
                }
            });
        }
        // Restore sort
        var sortCol = params.get("sort");
        var sortAsc = params.get("asc");
        if (sortCol && filterState[tabId]) {
            sortState[tabId] = { col: sortCol, asc: sortAsc !== "0" };
            // Apply sort to the data
            if (tabRegistry[tabId]) {
                var data = tabRegistry[tabId].data;
                var asc = sortAsc !== "0";
                data.sort(function(a, b) {
                    var va = a[sortCol], vb = b[sortCol];
                    if (sortCol === "below_52w_high_pct") {
                        if (!Number.isFinite(va)) return Number.isFinite(vb) ? 1 : 0;
                        if (!Number.isFinite(vb)) return -1;
                    }
                    if (typeof va === "string") {
                        va = va.toLowerCase();
                        vb = (vb || "").toLowerCase();
                        return asc ? va.localeCompare(vb) : vb.localeCompare(va);
                    }
                    va = va ?? 0; vb = vb ?? 0;
                    return asc ? va - vb : vb - va;
                });
                // Update header styles
                var tableEl = document.getElementById(tabRegistry[tabId].tableId);
                if (tableEl) {
                    var ths = tableEl.querySelectorAll("thead th");
                    ths.forEach(function(h) { h.classList.remove("sorted-asc", "sorted-desc"); });
                    ths.forEach(function(h, i) {
                        // Match by finding the header def — use textContent comparison as fallback
                        if (h.textContent.trim().toLowerCase().replace(/[^a-z0-9]/g, "").includes(sortCol.replace(/[^a-z0-9]/g, ""))) {
                            h.classList.add(asc ? "sorted-asc" : "sorted-desc");
                        }
                    });
                }
            }
            applyFilters(tabId);
        } else if (filterState[tabId]) {
            applyFilters(tabId);
        }
    }

    // === INIT ===
    async function init() {
        const genesis = loadGenesisWatch();
        void loadSectorEtfs().then(snapshot => {
            renderSectorEtfs(snapshot);
            setupScrollFade(document.getElementById("tab-sector-etfs"));
            requestAnimationFrame(sizeTableWraps);
        });
        try {
            const [scannerResp] = await Promise.all([
                fetch("/data/scanner_data.json?v=" + Date.now()),
                computeBtcRisk(),
                computeSpyRisk()
            ]);
            lastRiskRefreshClose = riskMarketCloseKey(new Date());
            DATA = await scannerResp.json();
            document.getElementById("loading").style.display = "none";
            document.getElementById("data-date").innerHTML =
                `<span class="pill pill-date">Data: ${DATA.meta.date}</span><span class="pill pill-count">${DATA.meta.total_stocks} stocks</span>`;
            renderIndexHeader();
            renderAll();
            setupTabs();
            setupScrollFade();
            requestAnimationFrame(sizeTableWraps);
            restoreFromURL();
            // A slow or invalid watch snapshot must not block the core scanner.
            void genesis.then(snapshot => {
                try {
                    renderGenesisWatch(snapshot);
                    setupScrollFade(document.getElementById("tab-genesis"));
                    if (document.querySelector('.tab.active')?.dataset.tab === "genesis") restoreFromURL();
                    requestAnimationFrame(sizeTableWraps);
                } catch {
                    renderGenesisWatch(null);
                }
            });
        } catch (err) {
            document.getElementById("loading").textContent =
                "Error loading data. Run: python3 scripts/process_ema.py";
            console.error(err);
        }
    }

    // === TABS ===
    function setupTabs() {
        document.querySelectorAll(".tab").forEach((btn) => {
            btn.addEventListener("click", () => {
                document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
                document.querySelectorAll(".tab-content").forEach((s) => s.classList.remove("active"));
                btn.classList.add("active");
                document.getElementById("tab-" + btn.dataset.tab).classList.add("active");
                // Scroll to top — sticky header stays in place
                window.scrollTo({ top: 0, behavior: "instant" });
                syncURL();
                requestAnimationFrame(sizeTableWraps);
            });
        });
    }

    // === RENDER ALL ===
    function renderAll() {
        renderDashboard();
        renderScanner();
        renderPullbacks();
        renderMomentum();
        renderBears();
        renderOpportunities();
        renderOutperformers();
        renderSectors();
        renderCrossovers();
    }

    // === HELPERS ===
    function fmt(val, decimals = 2) {
        if (val == null || isNaN(val)) return "-";
        return Number(val).toFixed(decimals);
    }

    function fmtPct(val) {
        if (val == null || isNaN(val)) return "-";
        const s = (val >= 0 ? "+" : "") + Number(val).toFixed(2) + "%";
        return s;
    }

    function fmtPrice(val) {
        if (val == null) return "-";
        if (val >= 10000) return "$" + Number(val).toLocaleString("en-US", { maximumFractionDigits: 0 });
        return "$" + Number(val).toFixed(2);
    }

    function fmtCap(val) {
        if (val == null) return "-";
        return "$" + Number(val).toFixed(1) + "B";
    }

    function escapeHtml(value) {
        return String(value ?? "").replace(/[&<>"']/g, function (ch) {
            return ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch];
        });
    }

    function safeNoteType(type, fallback) {
        const value = String(type || fallback || "caution");
        return /^[a-z0-9_-]+$/i.test(value) ? value : fallback;
    }

    function colorClass(val) {
        if (val > 0) return "pos";
        if (val < 0) return "neg";
        return "neutral";
    }

    function signalClass(signal) {
        if (signal === "Full Bull") return "signal-full-bull";
        if (signal.startsWith("Bull Pullback")) return "signal-bull-pullback";
        if (signal === "Bull Breakdown") return "signal-bull-breakdown";
        if (signal === "Bullish (unstacked)") return "signal-bullish-unstacked";
        if (signal === "Full Bear") return "signal-full-bear";
        if (signal.startsWith("Bear Rally")) return "signal-bear-rally";
        if (signal === "Bearish (unstacked)") return "signal-bearish-unstacked";
        return "";
    }

    function signalBadge(signal) {
        signal = signal || "";
        return `<span class="signal ${signalClass(signal)}">${escapeHtml(signal)}</span>`;
    }

    function volBadge(volQuality) {
        if (!volQuality || volQuality === "Normal" || volQuality === "Normal Vol") {
            return `<span class="vol-badge vol-normal">Normal Vol</span>`;
        }
        if (volQuality === "Low Vol") {
            return `<span class="vol-badge vol-low">Low Vol</span>`;
        }
        if (volQuality === "High Vol") {
            return `<span class="vol-badge vol-high">High Vol</span>`;
        }
        return `<span class="vol-badge vol-normal">${escapeHtml(volQuality)}</span>`;
    }

    const SPECIAL_SECTOR_FILTERS = {
        MAG7: ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "GOOG", "META", "TSLA"]
    };

    function matchesSpecialSectorFilter(row, filterName) {
        const symbols = SPECIAL_SECTOR_FILTERS[filterName];
        return !!(symbols && row.symbol && symbols.includes(row.symbol.toUpperCase()));
    }

    function pctCell(val) {
        return `<td class="num ${colorClass(val)}">${fmtPct(val)}</td>`;
    }

    function formatAlert(text) {
        if (!text) return "-";
        return text.split("; ").map((part) => {
            if (part.includes("bullish cross potential")) {
                return `<span class="alert-bull">${escapeHtml(part)}</span>`;
            } else if (part.includes("bearish cross risk")) {
                return `<span class="alert-bear">${escapeHtml(part)}</span>`;
            }
            return escapeHtml(part);
        }).join("<br>");
    }

    // === INDEX CONTEXT ===
    const WORKER_URL = 'https://daveybitcoins-api.dave-erazo78.workers.dev';

    const indexQuotes = new Map();
    const indexQuoteClock = new Intl.DateTimeFormat('en-US', {
        timeZone: 'America/New_York', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'
    });

    function validIndexQuote(price, timestamp) {
        return Number.isFinite(price) && price > 0 && Number.isFinite(timestamp) && timestamp > 0
            && timestamp * 1000 <= Date.now() + 60000;
    }

    function renderIndexQuote(symbol) {
        const quote = indexQuotes.get(symbol);
        if (!quote) return 'No quote available · showing saved close below';
        const stamp = new Date(quote.timestamp * 1000);
        return `Latest quote: <strong>${fmtPrice(quote.price)}</strong> · <time datetime="${stamp.toISOString()}">${escapeHtml(indexQuoteClock.format(stamp))} ET</time>`;
    }

    function currentSummary() {
        const summary = DATA.ai_summary;
        if (!summary?.market_overview || !DATA.meta?.date || !DATA.meta?.generated_at
            || (DATA.meta.latest_completed_session && DATA.meta.latest_completed_session !== DATA.meta.date)
            || summary.source_date !== DATA.meta.date
            || summary.source_generated_at !== DATA.meta.generated_at
            || String(summary.model || "").toLowerCase().includes("claude")) return null;
        return summary;
    }

    function renderIndexHeader() {
        if (!DATA.index_context || DATA.index_context.length === 0) return;
        const el = document.getElementById("data-date");
        let html = el.innerHTML;
        if (DATA.meta.latest_completed_session && DATA.meta.date < DATA.meta.latest_completed_session) {
            html += `<span class="pill pill-neutral">Equity update pending · latest close ${escapeHtml(DATA.meta.latest_completed_session)}</span>`;
        }
        DATA.index_context.forEach(idx => {
            const cls = idx.symbol === "BTC" ? "pill-btc" : idx.symbol === "SPY" ? "pill-spy" : "pill-qqq";
            html += `<span class="pill ${cls}" id="pill-${escapeHtml(idx.symbol)}"><strong>${escapeHtml(idx.symbol)}</strong> <span class="pill-price">${fmtPrice(idx.price)}</span></span>`;
        });
        if (DATA.vix_context) {
            const vix = DATA.vix_context.level;
            const cls = vix < 15 ? "pill-vix-low" : vix < 20 ? "pill-vix-mid" : vix < 30 ? "pill-vix-high" : "pill-vix-extreme";
            const dailyPct = vix / Math.sqrt(252);
            const spyIdx = DATA.index_context.find(i => i.symbol === "SPY");
            const dailyDollar = spyIdx ? (spyIdx.price * dailyPct / 100) : null;
            let vixText = `<strong>VIX</strong> <span class="pill-price">${vix.toFixed(1)}</span> <span class="pill-detail">±${dailyPct.toFixed(2)}%`;
            if (dailyDollar) vixText += ` / ±$${dailyDollar.toFixed(2)}`;
            vixText += `</span>`;
            html += `<span class="pill ${cls}" id="pill-VIX">${vixText}</span>`;
        }
        const summary = currentSummary();
        if (summary) {
            const s = summary.market_overview;
            const cls = s.bias === "bullish" ? "pill-bull" : s.bias === "bearish" ? "pill-bear" : "pill-neutral";
            html += `<span class="pill ${cls}">${escapeHtml(s.bias_label)}</span>`;
        }
        el.innerHTML = html;
        refreshLivePrices();
    }

    async function refreshLivePrices() {
        const updates = [];
        updates.push(
            fetch(WORKER_URL + '/api/quote?symbol=SPY', { signal: AbortSignal.timeout(5000) }).then(r => r.ok ? r.json() : null).then(d => d && d.c ? { symbol: 'SPY', price: d.c, timestamp: d.t } : null).catch(() => null),
            fetch(WORKER_URL + '/api/quote?symbol=QQQ', { signal: AbortSignal.timeout(5000) }).then(r => r.ok ? r.json() : null).then(d => d && d.c ? { symbol: 'QQQ', price: d.c, timestamp: d.t } : null).catch(() => null),
            fetch('https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd&include_last_updated_at=true', { signal: AbortSignal.timeout(5000) }).then(r => r.ok ? r.json() : null).then(d => d && d.bitcoin ? { symbol: 'BTC', price: d.bitcoin.usd, timestamp: d.bitcoin.last_updated_at } : null).catch(() => null)
        );
        const results = await Promise.all(updates);
        results.forEach(r => {
            if (!r || !validIndexQuote(r.price, r.timestamp) || r.timestamp < (indexQuotes.get(r.symbol)?.timestamp ?? 0)) return;
            indexQuotes.set(r.symbol, r);
            document.querySelectorAll(`[data-index-quote="${r.symbol}"]`).forEach(row => { row.innerHTML = renderIndexQuote(r.symbol); });
            // Update header pill
            const pill = document.getElementById('pill-' + r.symbol);
            if (pill) {
                const priceEl = pill.querySelector('.pill-price');
                if (priceEl) priceEl.textContent = fmtPrice(r.price);
                if (Number.isFinite(r.timestamp) && r.timestamp > 0) {
                    let stamp = pill.querySelector('.quote-time');
                    if (!stamp) { stamp = document.createElement('span'); stamp.className = 'quote-time'; pill.appendChild(stamp); }
                    stamp.textContent = ' · Quote ' + new Date(r.timestamp * 1000).toISOString().slice(0,16).replace('T',' ') + ' UTC';
                }
            }
            // Header quotes are live; analytical cards retain their saved price.
        });
    }

    setInterval(function() {
        if (document.visibilityState === 'hidden') return;
        refreshLivePrices();
        refreshRiskCards();
    }, 60000);
    // The timer checks eligibility; risk data is fetched only once after each
    // weekday close. Explicit New York time also handles daylight saving time.
    function riskMarketCloseKey(now) {
        const parts = Object.fromEntries(new Intl.DateTimeFormat('en-US', {
            timeZone: 'America/New_York', weekday: 'short', year: 'numeric',
            month: '2-digit', day: '2-digit', hour: '2-digit', hourCycle: 'h23'
        }).formatToParts(now).map(part => [part.type, part.value]));
        if (parts.weekday === 'Sat' || parts.weekday === 'Sun' || Number(parts.hour) < 16) return null;
        return `${parts.year}-${parts.month}-${parts.day}`;
    }
    let lastRiskRefreshClose = null;
    let riskRefreshing = false;
    async function refreshRiskCards() {
        const closeKey = riskMarketCloseKey(new Date());
        if (!closeKey || closeKey === lastRiskRefreshClose || !DATA || riskRefreshing || document.visibilityState === 'hidden') return;
        lastRiskRefreshClose = closeKey;
        riskRefreshing = true;
        try {
            await Promise.all([computeBtcRisk(), computeSpyRisk()]);
            document.querySelectorAll('.index-context-card').forEach(card => {
                card.outerHTML = renderIndexCard();
            });
        } finally { riskRefreshing = false; }
    }
    document.addEventListener('visibilitychange', refreshRiskCards);

    function riskColor(r) {
        const stops = [[0,[104,130,156]],[0.16,[80,155,118]],[0.32,[88,197,111]],[0.48,[255,191,99]],[0.64,[247,147,26]],[0.78,[228,96,69]],[0.90,[239,93,79]],[1,[122,32,25]]];
        let lo = stops[0], hi = stops[stops.length - 1];
        for (let i = 0; i < stops.length - 1; i++) {
            if (r >= stops[i][0] && r <= stops[i + 1][0]) { lo = stops[i]; hi = stops[i + 1]; break; }
        }
        const t = (r - lo[0]) / (hi[0] - lo[0] || 1);
        const c = lo[1].map((v, j) => Math.round(v + t * (hi[1][j] - v)));
        return `rgb(${c[0]},${c[1]},${c[2]})`;
    }

    function classifyRisk(risk, symbol = "SPY") {
        const limits = [0.1, symbol === 'BTC' ? 0.25 : 0.3, 0.5, 0.75, 0.9, Infinity];
        const names = ['Generational', 'Accumulate', 'Neutral', 'Elevated', 'Caution', 'Euphoria'];
        const colors = ['#5b9ed1', '#62b582', '#d4b94f', '#d99048', '#d57350', '#d65d65'];
        const i = limits.findIndex(limit => risk < limit);
        return { zone: names[i], zone_color: colors[i] };
    }

    function renderRiskBar(risk_combo, zone, zone_color, href, label, riskLabel, reading) {
        if (risk_combo == null) return "";
        const r = risk_combo;
        const color = riskColor(r);
        const barGrad = "linear-gradient(90deg,#68829c 0%,#509b76 18%,#58c56f 34%,#ffbf63 52%,#f7931a 70%,#e46045 86%,#7a2019 100%)";
        const model = riskLabel === "200W Risk" ? "200w-trailing20y-weekly" : "combined-structural-momentum";
        return `
            <div class="risk-bar-wrap" data-risk-asset="${label}" data-risk-model="${model}" data-risk-value="${r.toFixed(6)}" style="margin-top:0.5rem;padding:0.4rem 0.5rem;border:1px solid var(--border);border-radius:6px;background:var(--bg);">
                <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.75rem;">
                    <span class="index-risk-label">${riskLabel}</span>
                    <strong style="color:${color};font-family:'JetBrains Mono',monospace;font-size:0.85rem;">${r.toFixed(3)}</strong>
                </div>
                <div style="position:relative;height:6px;margin:0.3rem 0;border-radius:3px;background:${barGrad};">
                    <div style="position:absolute;top:-2px;left:${r*100}%;width:2px;height:10px;background:#fff;border-radius:1px;transform:translateX(-1px);box-shadow:0 0 3px rgba(0,0,0,0.5);"></div>
                </div>
                <div style="text-align:center;font-size:0.7rem;font-weight:600;color:${zone_color || color};letter-spacing:0.05em;">${(zone || "").toUpperCase()}</div>
                <div style="display:flex;justify-content:space-between;margin-top:0.25rem;font-size:0.56rem;color:var(--text-dim);opacity:0.75;">
                    <span>0.10</span><span>${label === "BTC" ? "0.25" : "0.30"}</span><span>0.50</span><span>0.75</span><span>0.90</span>
                </div>
                ${reading ? `<div class="index-risk-source" style="text-align:center;font-size:0.65rem;color:var(--text-dim);">Risk input: ${reading.quoteTime ? `${fmtPrice(reading.price)} quote · <time datetime="${new Date(reading.quoteTime * 1000).toISOString()}">${escapeHtml(indexQuoteClock.format(reading.quoteTime * 1000))} ET</time>` : `saved history through ${escapeHtml(reading.date)}`}</div>` : ''}
                ${href ? `<a href="${href}" style="display:block;text-align:center;margin-top:0.3rem;font-size:0.65rem;color:var(--accent);text-decoration:none;opacity:0.8;">View Full ${label} Metric \u2192</a>` : ''}
            </div>`;
    }

    function renderBtcRisk(idx) {
        const src = btcRiskData;
        if (!src) return "";
        return renderRiskBar(src.risk_combo, src.zone, src.zone_color, "/risk-metric/", "BTC", "Combined Risk", src);
    }

    // BTC combined risk — computed client-side from data.csv + live CoinGecko price
    let btcRiskData = null;

    async function computeBtcRisk() {
        try {
            const { bitcoinSnapshot } = await import('/market-models.js?v=4eb3d098aca71869');
            const resp = await fetch('/data.csv?v=' + Date.now());
            if (!resp.ok) throw new Error('BTC history unavailable');
            const raw = (await resp.text()).trim().split('\n').slice(1).map(row => {
                const [date, price] = row.split(',');
                return [date, Number(price)];
            }).filter(row => Number.isFinite(row[1]) && row[1] > 0);
            let quoteTime = null;
            try {
                const response = await fetch('https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd&include_last_updated_at=true', { signal: AbortSignal.timeout(5000) });
                const data = await response.json();
                const price = data.bitcoin?.usd, timestamp = data.bitcoin?.last_updated_at;
                if (Number.isFinite(price) && price > 0 && Number.isFinite(timestamp) && timestamp > 0 && timestamp * 1000 <= Date.now() + 60000 && Date.now() - timestamp * 1000 <= 3600000) {
                    const date = new Date(timestamp * 1000).toISOString().slice(0, 10);
                    if (date > raw.at(-1)[0]) {
                        raw.push([date, price]);
                        quoteTime = timestamp;
                    }
                }
            } catch { /* Use saved history when quotes are unavailable. */ }
            const point = bitcoinSnapshot(raw);
            btcRiskData = Object.assign({ risk_combo: point.risk, price: point.price, date: point.date, quoteTime }, classifyRisk(point.risk, 'BTC'));
        } catch (e) {
            console.warn('BTC risk computation failed:', e);
        }
    }

    // SPY uses the dashboard weekly model with its live-price overlay.
    let spyRiskData = null;

    async function computeEquityRisk(symbol, csvUrl) {
        const resp = await fetch(csvUrl + '?v=' + Date.now());
        if (!resp.ok) throw new Error('Risk history unavailable');
        const text = await resp.text();
        const rows = text.trim().split('\n').slice(1);
        const raw = rows.map(row => {
            const [date, price] = row.split(',');
            return [date, parseFloat(price)];
        }).filter(row => !isNaN(row[1]));

        let quote = null;
        try {
            const response = await fetch(WORKER_URL + '/api/quote?symbol=' + symbol, { signal: AbortSignal.timeout(5000) });
            if (response.ok) {
                const candidate = await response.json();
                if (validIndexQuote(candidate?.c, candidate?.t)) quote = candidate;
            }
        } catch { /* Fall back to the saved weekly signal. */ }
        const { spySnapshot } = await import('/market-models.js?v=4eb3d098aca71869');
        const point = spySnapshot(raw, quote);
        return Object.assign({ risk_combo: point.risk, price: point.price, date: point.date, quoteTime: point.live ? quote.t : null }, classifyRisk(point.risk, symbol));
    }

    async function computeSpyRisk() {
        try {
            spyRiskData = await computeEquityRisk('SPY', '/data_spy.csv');
        } catch (e) {
            console.warn('SPY risk computation failed:', e);
        }
    }

    function renderSpyRisk() {
        if (!spyRiskData) return "";
        return renderRiskBar(spyRiskData.risk_combo, spyRiskData.zone, spyRiskData.zone_color, "/spy-risk-metric/", "SPY", "200W Risk", spyRiskData);
    }

    function renderIndexCard() {
        if (!DATA.index_context || DATA.index_context.length === 0) return "";
        return `
            <div class="card index-context-card">
                <h2>Market Index Context</h2>
                <p class="index-data-note" style="color:var(--text-dim);font-size:0.75rem;margin:0 0 1rem;">Equities as of ${escapeHtml(DATA.meta.date)} (completed session).${DATA.index_context.find(idx => idx.symbol === 'BTC')?.as_of ? ` BTC as of ${escapeHtml(DATA.index_context.find(idx => idx.symbol === 'BTC').as_of)}; refreshes independently.` : ''} EMA signals and returns use the saved snapshot. Quotes and risk inputs are labeled separately.</p>
                <div class="stats-row">
                    ${DATA.index_context.filter(idx => idx.symbol !== 'QQQ').map(idx => `
                        <div class="stat-box">
                            <div class="value" style="font-size:1.2rem;">
                                ${idx.symbol === 'BTC' ? `<a href="/risk-metric/" style="color:inherit;text-decoration:none;">${idx.symbol}</a>` : idx.symbol === 'SPY' ? `<a href="/spy-risk-metric/" style="color:inherit;text-decoration:none;">${idx.symbol}</a>` : idx.symbol} ${signalBadge(idx.signal)} ${idx.vol_quality ? volBadge(idx.vol_quality) : ''}
                            </div>
                            <div class="label index-quote-row" style="font-size:0.75rem;" data-index-quote="${escapeHtml(idx.symbol)}">${renderIndexQuote(idx.symbol)}</div>
                            <div class="label index-price-row"><span style="font-size:0.7rem;">Saved close (${escapeHtml(idx.as_of || DATA.meta.date)}):</span> <strong class="index-price">${fmtPrice(idx.price)}</strong> <span class="${colorClass(idx.chg_1d)}">${fmtPct(idx.chg_1d)}</span> <span style="font-size:0.7rem;color:var(--text-dim);">${idx.rel_vol ? idx.rel_vol.toFixed(2) + 'x vol' : ''}</span></div>
                            <div class="index-ma-grid">
                                ${[[8, idx.ema8, idx.price_vs_8w], [13, idx.ema13, idx.price_vs_13w], [21, idx.ema21, idx.price_vs_21w]].map(([weeks, average, change]) => `
                                    <div class="index-ma ${colorClass(change)}">
                                        <strong class="index-ma-value"><span class="index-ma-label">${weeks}W:</span> ${fmtPrice(average)}</strong>
                                        <span class="index-ma-change">${fmtPct(change)} vs ${weeks}W</span>
                                    </div>
                                `).join('')}
                            </div>
                            <div class="index-performance">
                                <span><strong>1D:</strong> <span class="${colorClass(idx.chg_1d)}">${fmtPct(idx.chg_1d)}</span></span>
                                <span><strong>1W:</strong> <span class="${colorClass(idx.chg_1w)}">${fmtPct(idx.chg_1w)}</span></span>
                                <span><strong>1M:</strong> <span class="${colorClass(idx.chg_1m)}">${fmtPct(idx.chg_1m)}</span></span>
                            </div>
                            ${idx.crossover_alert && !['SPY','QQQ','BTC'].includes(idx.symbol) ? `<div class="alert-text" style="font-size:0.72rem;margin:0.4rem auto 0;padding:0.35rem 0.5rem;text-align:center;border:1px solid var(--border);border-radius:4px;background:var(--bg);">${formatAlert(idx.crossover_alert)}</div>` : ''}
                            ${idx.symbol === 'BTC' ? renderBtcRisk(idx) : idx.symbol === 'SPY' ? renderSpyRisk() : ''}
                        </div>
                    `).join("")}
                </div>
            </div>`;
    }

    // === FILTER / SEARCH ===
    function registerTab(tabId, data, tableId, renderRowFn) {
        tabRegistry[tabId] = { data, tableId, renderRowFn };
        if (!filterState[tabId]) {
            filterState[tabId] = { search: "", selectedTickers: [], filters: {} };
        }
    }

    function buildToolbar(tabId, data, headers) {
        const filterHeaders = headers.filter((h) => h.filter);
        let html = '<div class="toolbar">';
        html += '<div class="ticker-search-wrap" data-tab-id="' + tabId + '">';
        html += '<div class="ticker-chips" id="chips-' + tabId + '"></div>';
        html += '<input type="text" class="search-input" aria-label="Search ticker or company name" placeholder="Search ticker or name\u2026" data-tab-id="' + tabId + '">';
        html += '<div class="ticker-dropdown" id="dropdown-' + tabId + '"></div>';
        html += '</div>';
        if (filterHeaders.some((h) => h.key === "sector")) {
            Object.keys(SPECIAL_SECTOR_FILTERS).forEach((filterName) => {
                html += '<button type="button" class="multi-select-btn special-filter-btn" data-tab-id="' + tabId + '" data-key="sector" data-value="' + escapeHtml(filterName) + '">' + escapeHtml(filterName) + '</button>';
            });
        }
        filterHeaders.forEach((h) => {
            let values = [...new Set(data.map((d) => d[h.key]))].filter(Boolean).sort();
            if (h.key === "sector") {
                values = Object.keys(SPECIAL_SECTOR_FILTERS).concat(values);
            }
            if (values.length > 1) {
                const id = 'ms-' + tabId + '-' + h.key;
                html += '<div class="multi-select" id="' + id + '" data-tab-id="' + tabId + '" data-key="' + h.key + '">';
                var pluralLabel = h.label.endsWith('s') || h.label.endsWith('y') ? h.label : h.label + 's';
                html += '<button type="button" class="multi-select-btn">All ' + pluralLabel + ' <span class="multi-select-badge" style="display:none"></span></button>';
                html += '<div class="multi-select-dropdown">';
                values.forEach((v) => {
                    html += '<label class="multi-select-item"><input type="checkbox" value="' + escapeHtml(v) + '"> ' + escapeHtml(v) + '</label>';
                });
                html += '<div class="multi-select-clear">Clear all</div>';
                html += '</div></div>';
            }
        });
        html += '<span class="filter-count" id="count-' + tabId + '"></span>';
        html += '</div>';
        return html;
    }

    function applyFilters(tabId) {
        const { data, tableId, renderRowFn } = tabRegistry[tabId];
        const state = filterState[tabId];
        let filtered = data;

        // If tickers are pinned, filter to only those symbols
        if (state.selectedTickers && state.selectedTickers.length > 0) {
            const pinned = state.selectedTickers.map(t => t.toUpperCase());
            filtered = filtered.filter((d) => d.symbol && pinned.includes(d.symbol.toUpperCase()));
        }

        // Text search further narrows (or live-filters if no chips)
        if (state.search) {
            const q = state.search.toLowerCase();
            filtered = filtered.filter((d) =>
                (d.symbol && d.symbol.toLowerCase().includes(q)) ||
                (d.name && d.name.toLowerCase().includes(q))
            );
        }

        Object.entries(state.filters).forEach(([key, val]) => {
            if (Array.isArray(val) && val.length > 0) {
                if (key === "sector") {
                    filtered = filtered.filter((d) =>
                        val.includes(d[key]) ||
                        val.some((filterName) => matchesSpecialSectorFilter(d, filterName))
                    );
                } else {
                    filtered = filtered.filter((d) => val.includes(d[key]));
                }
            } else if (val && !Array.isArray(val)) {
                if (key === "sector") {
                    filtered = filtered.filter((d) => d[key] === val || matchesSpecialSectorFilter(d, val));
                } else {
                    filtered = filtered.filter((d) => d[key] === val);
                }
            }
        });

        const table = document.getElementById(tableId);
        if (table) {
            table.querySelector("tbody").innerHTML = filtered.map(renderRowFn).join("");
        }

        const countEl = document.getElementById("count-" + tabId);
        if (countEl) {
            countEl.textContent = filtered.length < data.length
                ? filtered.length + " of " + data.length
                : "";
        }
        syncSpecialFilterButtons(tabId);
        syncURL();
    }

    function syncMultiSelectControl(tabId, key) {
        const selected = filterState[tabId] && Array.isArray(filterState[tabId].filters[key])
            ? filterState[tabId].filters[key]
            : [];
        const ms = document.querySelector('.multi-select[data-tab-id="' + tabId + '"][data-key="' + key + '"]');
        if (!ms) return;
        ms.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
            cb.checked = selected.includes(cb.value);
        });
        const badge = ms.querySelector(".multi-select-badge");
        if (badge) {
            if (selected.length > 0) {
                badge.textContent = selected.length;
                badge.style.display = '';
            } else {
                badge.style.display = 'none';
            }
        }
    }

    function syncSpecialFilterButtons(tabId) {
        const state = filterState[tabId];
        if (!state) return;
        document.querySelectorAll('.special-filter-btn[data-tab-id="' + tabId + '"]').forEach((btn) => {
            const selected = state.filters[btn.dataset.key];
            const isActive = Array.isArray(selected) && selected.includes(btn.dataset.value);
            btn.classList.toggle("active", isActive);
            btn.setAttribute("aria-pressed", isActive ? "true" : "false");
        });
    }

    function renderChips(tabId) {
        const container = document.getElementById("chips-" + tabId);
        if (!container) return;
        const tickers = filterState[tabId].selectedTickers || [];
        container.innerHTML = tickers.map(t =>
            '<span class="ticker-chip">' + escapeHtml(t) + '<button type="button" class="chip-remove" data-ticker="' + escapeHtml(t) + '">&times;</button></span>'
        ).join("");
        container.querySelectorAll(".chip-remove").forEach(btn => {
            btn.addEventListener("click", (e) => {
                e.stopPropagation();
                const ticker = btn.dataset.ticker;
                filterState[tabId].selectedTickers = filterState[tabId].selectedTickers.filter(t => t !== ticker);
                renderChips(tabId);
                applyFilters(tabId);
            });
        });
    }

    function showDropdown(tabId, query) {
        const dropdown = document.getElementById("dropdown-" + tabId);
        if (!dropdown || !tabRegistry[tabId]) return;
        const data = tabRegistry[tabId].data;
        const selected = filterState[tabId].selectedTickers || [];
        const q = query.toLowerCase();

        if (!q) { dropdown.innerHTML = ""; dropdown.style.display = "none"; return; }

        const matches = data.filter(d =>
            (d.symbol && d.symbol.toLowerCase().includes(q)) ||
            (d.name && d.name.toLowerCase().includes(q))
        ).filter(d => !selected.includes(d.symbol))
         .slice(0, 8);

        if (matches.length === 0) { dropdown.innerHTML = ""; dropdown.style.display = "none"; return; }

        dropdown.innerHTML = matches.map(d =>
            '<div class="ticker-option" data-symbol="' + escapeHtml(d.symbol) + '"><strong>' + escapeHtml(d.symbol) + '</strong> <span>' + escapeHtml(d.name) + '</span></div>'
        ).join("");
        dropdown.style.display = "block";

        dropdown.querySelectorAll(".ticker-option").forEach(opt => {
            opt.addEventListener("mousedown", (e) => {
                e.preventDefault();
                addTicker(tabId, opt.dataset.symbol);
            });
        });
    }

    function addTicker(tabId, symbol) {
        const state = filterState[tabId];
        if (!state.selectedTickers) state.selectedTickers = [];
        const upper = symbol.toUpperCase();
        if (state.selectedTickers.includes(upper)) return;
        state.selectedTickers.push(upper);
        state.search = "";
        const input = document.querySelector('.search-input[data-tab-id="' + tabId + '"]');
        if (input) input.value = "";
        const dropdown = document.getElementById("dropdown-" + tabId);
        if (dropdown) { dropdown.innerHTML = ""; dropdown.style.display = "none"; }
        renderChips(tabId);
        applyFilters(tabId);
    }

    function setupToolbar(tabId) {
        const searchInput = document.querySelector('.search-input[data-tab-id="' + tabId + '"]');
        if (searchInput) {
            searchInput.addEventListener("input", (e) => {
                filterState[tabId].search = e.target.value;
                showDropdown(tabId, e.target.value);
                applyFilters(tabId);
            });
            searchInput.addEventListener("keydown", (e) => {
                if (e.key === "Enter") {
                    e.preventDefault();
                    const q = searchInput.value.trim();
                    if (!q) return;
                    // Try exact symbol match first, then first dropdown match
                    const data = tabRegistry[tabId] ? tabRegistry[tabId].data : [];
                    const exact = data.find(d => d.symbol && d.symbol.toUpperCase() === q.toUpperCase());
                    if (exact) {
                        addTicker(tabId, exact.symbol);
                    } else {
                        const partial = data.find(d =>
                            (d.symbol && d.symbol.toLowerCase().includes(q.toLowerCase())) ||
                            (d.name && d.name.toLowerCase().includes(q.toLowerCase()))
                        );
                        if (partial) addTicker(tabId, partial.symbol);
                    }
                } else if (e.key === "Backspace" && !searchInput.value) {
                    // Remove last chip on backspace in empty input
                    const tickers = filterState[tabId].selectedTickers;
                    if (tickers && tickers.length > 0) {
                        tickers.pop();
                        renderChips(tabId);
                        applyFilters(tabId);
                    }
                }
            });
            searchInput.addEventListener("blur", () => {
                setTimeout(() => {
                    const dropdown = document.getElementById("dropdown-" + tabId);
                    if (dropdown) { dropdown.style.display = "none"; }
                }, 150);
            });
            searchInput.addEventListener("focus", () => {
                if (searchInput.value.trim()) showDropdown(tabId, searchInput.value);
            });
        }
        document.querySelectorAll('.special-filter-btn[data-tab-id="' + tabId + '"]').forEach((btn) => {
            btn.addEventListener('click', () => {
                const key = btn.dataset.key;
                const value = btn.dataset.value;
                const filters = filterState[tabId].filters;
                const selected = Array.isArray(filters[key]) ? filters[key].slice() : [];
                const idx = selected.indexOf(value);
                if (idx >= 0) selected.splice(idx, 1);
                else selected.push(value);
                filters[key] = selected;
                syncMultiSelectControl(tabId, key);
                applyFilters(tabId);
            });
        });
        // Multi-select dropdowns
        document.querySelectorAll('.multi-select[data-tab-id="' + tabId + '"]').forEach((ms) => {
            const key = ms.dataset.key;
            const btn = ms.querySelector('.multi-select-btn');
            const badge = ms.querySelector('.multi-select-badge');
            const checkboxes = ms.querySelectorAll('input[type="checkbox"]');
            const clearBtn = ms.querySelector('.multi-select-clear');
            const label = btn.textContent.trim();

            function updateState() {
                const selected = [];
                checkboxes.forEach((cb) => { if (cb.checked) selected.push(cb.value); });
                filterState[tabId].filters[key] = selected;
                if (selected.length > 0) {
                    badge.textContent = selected.length;
                    badge.style.display = '';
                } else {
                    badge.style.display = 'none';
                }
                applyFilters(tabId);
            }

            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                // Close other open multi-selects
                document.querySelectorAll('.multi-select.open').forEach((other) => {
                    if (other !== ms) other.classList.remove('open');
                });
                ms.classList.toggle('open');
            });

            checkboxes.forEach((cb) => {
                cb.addEventListener('change', updateState);
            });

            clearBtn.addEventListener('click', () => {
                checkboxes.forEach((cb) => { cb.checked = false; });
                updateState();
            });
        });

        // Close dropdowns on outside click
        document.addEventListener('click', (e) => {
            if (!e.target.closest('.multi-select')) {
                document.querySelectorAll('.multi-select.open').forEach((ms) => ms.classList.remove('open'));
            }
        });
    }

    // === SORTABLE TABLE ===
    function makeSortable(tableEl, data, tabId, renderRowFn, headerDefs) {
        const thead = tableEl.querySelector("thead tr");
        thead.querySelectorAll("th").forEach((th, i) => {
            th.addEventListener("click", () => {
                const key = headerDefs[i].key;
                if (!key) return;
                const state = sortState[tabId] || {};
                const asc = state.col === key ? !state.asc : headerDefs[i].defaultAsc !== false;
                sortState[tabId] = { col: key, asc };

                data.sort((a, b) => {
                    let va = a[key], vb = b[key];
                    if (key === "below_52w_high_pct") {
                        if (!Number.isFinite(va)) return Number.isFinite(vb) ? 1 : 0;
                        if (!Number.isFinite(vb)) return -1;
                    }
                    if (typeof va === "string") {
                        va = va.toLowerCase();
                        vb = (vb || "").toLowerCase();
                        return asc ? va.localeCompare(vb) : vb.localeCompare(va);
                    }
                    va = va ?? 0;
                    vb = vb ?? 0;
                    return asc ? va - vb : vb - va;
                });

                // Update header styles
                thead.querySelectorAll("th").forEach((h) => {
                    h.classList.remove("sorted-asc", "sorted-desc");
                });
                th.classList.add(asc ? "sorted-asc" : "sorted-desc");

                // Re-render body (respects active filters)
                if (tabRegistry[tabId]) {
                    applyFilters(tabId);
                } else {
                    const tbody = tableEl.querySelector("tbody");
                    tbody.innerHTML = data.map(renderRowFn).join("");
                }
            });
        });
    }

    // === AI SUMMARY ===
    // === DASHBOARD (merged with AI Summary) ===
    function renderDashboard() {
        const el = document.getElementById("tab-dashboard");
        const d = DATA.dashboard;
        const s = currentSummary();

        const bullCount = d.signals
            .filter((s) => ["Full Bull", "Bullish (unstacked)", "Bull Pullback \u2192 13W", "Bull Pullback \u2192 21W"].includes(s.signal))
            .reduce((sum, s) => sum + s.count, 0);
        const bearCount = d.signals
            .filter((s) => ["Full Bear", "Bearish (unstacked)", "Bear Rally \u2192 13W", "Bear Rally above 13W"].includes(s.signal))
            .reduce((sum, s) => sum + s.count, 0);

        let aiHtml = "";
        if (s && s.market_overview) {
            aiHtml = `
            <div class="card">
                <h2>${escapeHtml(s.market_overview.headline)}</h2>
                <p>${escapeHtml(s.market_overview.detail)}</p>
                <p class="summary-meta">Equity snapshot: ${escapeHtml(s.source_date)}. Generated by Codex &mdash;
                   ${new Date(s.generated_at).toLocaleString()}</p>
            </div>

            ${s.news_drivers && s.news_drivers.items && s.news_drivers.items.length > 0 ? `
            <div class="card">
                <h2>${escapeHtml(s.news_drivers.headline || "What Moved Markets")}</h2>
                ${s.news_drivers.summary ? '<p>' + escapeHtml(s.news_drivers.summary) + '</p>' : ''}
                <ul class="news-drivers-list">
                    ${s.news_drivers.items.map(item => `
                        <li>${escapeHtml(item.text)}</li>
                    `).join("")}
                </ul>
            </div>` : ''}

            ${s.reversal_candidates.items.length > 0 ? `
            <div class="card">
                <h2>${escapeHtml(s.reversal_candidates.headline)}</h2>
                <div class="notes-grid">
                    ${s.reversal_candidates.items.map(item => `
                        <div class="note-item ${safeNoteType(item.type, "bull")}">
                            <strong>${escapeHtml(item.symbol)} ${signalBadge(item.signal)}</strong>
                            ${item.crossover_detail
                                ? '<span class="alert-text"><span class="alert-bull">'
                                  + escapeHtml(item.crossover_detail) + '</span></span><br>'
                                : ''}
                            ${escapeHtml(item.note)}
                        </div>
                    `).join("")}
                </div>
            </div>` : ''}

            ${s.pullback_setups.items.length > 0 ? `
            <div class="card">
                <h2>${escapeHtml(s.pullback_setups.headline)}</h2>
                <div class="notes-grid">
                    ${s.pullback_setups.items.map(item => `
                        <div class="note-item ${safeNoteType(item.type, "bull")}">
                            <strong>${escapeHtml(item.symbol)} ${signalBadge(item.signal)} ${item.vol_quality ? volBadge(item.vol_quality) : ''}</strong>
                            ${item.price_vs_21w != null
                                ? '<span class="num ' + colorClass(item.price_vs_21w) + '">'
                                  + fmtPct(item.price_vs_21w) + ' vs 21W</span><br>'
                                : ''}
                            ${escapeHtml(item.note)}
                        </div>
                    `).join("")}
                </div>
            </div>` : ''}

            <div class="card">
                <h2>${escapeHtml(s.risk_warnings.headline)}</h2>
                <div class="notes-grid">
                    ${s.risk_warnings.items.map(item => `
                        <div class="note-item ${safeNoteType(item.type, "caution")}">
                            ${escapeHtml(item.text)}
                        </div>
                    `).join("")}
                </div>
            </div>`;
        }

        el.innerHTML = `
            ${renderIndexCard()}


            <div class="stats-row">
                <div class="stat-box">
                    <div class="value">${d.total}</div>
                    <div class="label">Total Stocks</div>
                </div>
                <div class="stat-box">
                    <div class="value pos">${bullCount}</div>
                    <div class="label">Bullish</div>
                </div>
                <div class="stat-box">
                    <div class="value neg">${bearCount}</div>
                    <div class="label">Bearish</div>
                </div>
                <div class="stat-box">
                    <div class="value" style="color:var(--yellow)">${d.total - bullCount - bearCount}</div>
                    <div class="label">Transitional</div>
                </div>
            </div>

            ${aiHtml}
        `;
    }

    // === FULL SCANNER ===
    function renderScanner() {
        const el = document.getElementById("tab-scanner");
        const data = DATA.full_scanner;

        const headers = [
            { label: "#", key: "rank" },
            { label: "Symbol", key: "symbol" },
            { label: "Name", key: "name" },
            { label: "Sector", key: "sector", filter: true },
            { label: "Price", key: "price" },
            { label: "Below 52W High %", key: "below_52w_high_pct" },
            { label: "Mkt Cap", key: "mkt_cap_b", defaultAsc: false },
            { label: "Rel Vol", key: "rel_vol" },
            { label: "Next FY P/E", key: "fwd_pe", defaultAsc: true },
            { label: "PEG", key: "peg", defaultAsc: true },
            { label: "8W EMA", key: "ema8" },
            { label: "13W EMA", key: "ema13" },
            { label: "21W EMA", key: "ema21" },
            { label: "vs 8W%", key: "price_vs_8w", defaultAsc: false },
            { label: "vs 13W%", key: "price_vs_13w", defaultAsc: false },
            { label: "vs 21W%", key: "price_vs_21w", defaultAsc: false },
            { label: "Signal", key: "signal", filter: true },
            { label: "1D Chg%", key: "chg_1d" },
            { label: "1W Chg%", key: "chg_1w" },
            { label: "Rating", key: "analyst" },
        ];

        const renderRow = (s) => `
            <tr>
                <td class="num">${s.rank}</td>
                <td><strong>${escapeHtml(s.symbol)}</strong></td>
                <td class="name-cell" title="${escapeHtml(s.name)}">${escapeHtml(s.name)}</td>
                <td>${escapeHtml(s.sector)}</td>
                <td class="num">${fmtPrice(s.price)}</td>
                <td class="num" title="${Number.isFinite(s.high_52w) ? '52-week high: ' + fmtPrice(s.high_52w) : '52-week high unavailable'}">${Number.isFinite(s.below_52w_high_pct) ? s.below_52w_high_pct.toFixed(2) + '%' : '—'}</td>
                <td class="num">${fmtCap(s.mkt_cap_b)}</td>
                <td class="num">${fmt(s.rel_vol)}</td>
                <td class="num">${s.fwd_pe != null ? s.fwd_pe.toFixed(1) + '×' : '—'}</td>
                <td class="num">${s.peg != null ? s.peg.toFixed(2) + '×' : '—'}</td>
                <td class="num">${fmtPrice(s.ema8)}</td>
                <td class="num">${fmtPrice(s.ema13)}</td>
                <td class="num">${fmtPrice(s.ema21)}</td>
                ${pctCell(s.price_vs_8w)}
                ${pctCell(s.price_vs_13w)}
                ${pctCell(s.price_vs_21w)}
                <td>${signalBadge(s.signal)}</td>
                ${pctCell(s.chg_1d)}
                ${pctCell(s.chg_1w)}
                <td>${escapeHtml(s.analyst)}</td>
            </tr>`;

        el.innerHTML = `
            <div class="card">
                <h2>Full Scanner &mdash; ${data.length} Stocks</h2>
                <p>Sorted by Price vs 21W EMA. Click column headers to re-sort. Below 52W High % measures the decline from the 52-week high (0% = at the high).</p>
                ${buildToolbar("scanner", data, headers)}
                <div class="table-wrap">
                    <table id="scanner-table">
                        <thead><tr>${headers.map((h) => `<th>${h.label}</th>`).join("")}</tr></thead>
                        <tbody>${data.map(renderRow).join("")}</tbody>
                    </table>
                </div>
            </div>
        `;

        registerTab("scanner", data, "scanner-table", renderRow);
        makeSortable(document.getElementById("scanner-table"), data, "scanner", renderRow, headers);
        setupToolbar("scanner");
    }


    async function loadSectorEtfs() {
        try {
            const response = await fetch("/data/sector_etfs.json", {
                cache: "no-cache", signal: AbortSignal.timeout(4000)
            });
            if (!response.ok) return null;
            const data = await response.json();
            const symbols = new Set("XLC XLY XLP XLE XLF XLV XLI XLB XLRE XLK XLU".split(" "));
            const date = new Date(data.as_of + "T00:00:00Z");
            if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== data.as_of ||
                !Array.isArray(data.rows) || data.rows.length !== symbols.size) return null;
            const valid = data.rows.every(row => row && symbols.delete(row.symbol) &&
                typeof row.name === "string" && ["Bullish", "Mixed", "Bearish"].includes(row.trend) &&
                ["price", "high_52w", "ema8", "ema13", "ema21"].every(k => Number.isFinite(row[k]) && row[k] > 0) &&
                ["from_high_pct", "chg_1d", "chg_5d", "chg_21d"].every(k => Number.isFinite(row[k])) &&
                row.from_high_pct <= .001);
            return valid ? data : null;
        } catch {
            return null;
        }
    }

    function renderSectorEtfs(snapshot) {
        const el = document.getElementById("tab-sector-etfs");
        if (!el) return;
        if (!snapshot) {
            el.innerHTML = '<div class="card"><h2>Sector ETFs</h2><p>Sector prices are unavailable right now. Refresh to try again.</p></div>';
            return;
        }
        const date = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" })
            .format(new Date(snapshot.as_of + "T00:00:00Z"));
        const headers = [
            { label: "Ticker", key: "symbol" }, { label: "Sector", key: "name" },
            { label: "Close", key: "price" }, { label: "52W high", key: "high_52w" },
            { label: "% from 52W high", key: "from_high_pct", defaultAsc: false },
            { label: "1D", key: "chg_1d", defaultAsc: false },
            { label: "5D", key: "chg_5d", defaultAsc: false },
            { label: "21D", key: "chg_21d", defaultAsc: false },
            { label: "Weekly trend", key: "trend" },
            { label: "8W EMA", key: "ema8" }, { label: "13W EMA", key: "ema13" },
            { label: "21W EMA", key: "ema21" }
        ];
        const money = n => '<td class="num">' + fmtPrice(n) + '</td>';
        const renderRow = row => '<tr><td><strong>' + escapeHtml(row.symbol) + '</strong></td><td>' +
            escapeHtml(row.name) + '</td>' + money(row.price) + money(row.high_52w) +
            pctCell(row.from_high_pct) + pctCell(row.chg_1d) + pctCell(row.chg_5d) + pctCell(row.chg_21d) +
            '<td>' + escapeHtml(row.trend) + '</td>' + money(row.ema8) + money(row.ema13) + money(row.ema21) + '</tr>';
        const data = snapshot.rows.slice().sort((a, b) => b.from_high_pct - a.from_high_pct || a.symbol.localeCompare(b.symbol));
        el.innerHTML = '<div class="card"><h2>Sector ETFs</h2><p><strong>Last verified close: ' + escapeHtml(date) +
            '.</strong> All 11 S&amp;P 500 sectors, closest to their 52-week highs first. Tap a column to sort.</p>' +
            '<div class="table-wrap" role="region" aria-label="Sector ETF comparison" tabindex="0"><table id="sector-etf-table">' +
            '<thead><tr>' + headers.map(h => '<th scope="col"><button type="button" class="multi-select-btn">' + h.label + '</button></th>').join("") +
            '</tr></thead><tbody>' + data.map(renderRow).join("") + '</tbody></table></div>' +
            '<details><summary>How these figures are calculated</summary><p>Distance is the regular-session close divided by the highest intraday price of the past 52 weeks, minus one. ' +
            'Changes are price returns over 1, 5 and 21 sessions, excluding distributions. Weekly EMAs use each week’s last available close, including the current week. ' +
            'Bullish means close &gt; 8W &gt; 13W &gt; 21W; bearish is the reverse. All other combinations are mixed. ' +
            'Source: Yahoo Finance regular-session bars. Refreshes independently after the U.S. close; a missing bar leaves the previous dated snapshot intact.</p></details></div>';
        makeSortable(document.getElementById("sector-etf-table"), data, "sector-etfs", renderRow, headers);
    }


    // === GENESIS WATCH ===
    async function loadGenesisWatch() {
        try {
            const response = await fetch("/data/genesis_watch.json", {
                cache: "no-cache", signal: AbortSignal.timeout(4000)
            });
            if (!response.ok) return null;
            const snapshot = await response.json();
            const valid = row => row && typeof row.symbol === "string" && typeof row.name === "string" &&
                [row.price, row.genesis, row.distance_pct].every(Number.isFinite) &&
                row.price > 0 && row.genesis > 0;
            const parsed = new Date(snapshot.as_of + "T00:00:00Z");
            if (!/^\d{4}-\d{2}-\d{2}$/.test(snapshot.as_of || "") ||
                !Number.isFinite(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== snapshot.as_of ||
                snapshot.band_pct !== 10 || !Array.isArray(snapshot.rows) ||
                !Number.isInteger(snapshot.screened) || snapshot.screened < snapshot.rows.length ||
                !snapshot.rows.every(row => valid(row) && Math.abs(row.distance_pct) <= 10 && Number.isFinite(row.mkt_cap_b))) return null;
            return snapshot;
        } catch {
            return null;
        }
    }

    function renderGenesisWatch(snapshot) {
        const el = document.getElementById("tab-genesis");
        if (!el) return;
        if (!snapshot) {
            el.innerHTML = '<div class="card"><h2>Genesis Watch</h2><p>The watchlist is unavailable right now. Refresh the page to try again.</p></div>';
            return;
        }
        const date = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" })
            .format(new Date(snapshot.as_of + "T00:00:00Z"));
        const data = snapshot.rows.slice().sort((a, b) => Math.abs(a.distance_pct) - Math.abs(b.distance_pct) || a.symbol.localeCompare(b.symbol));
        const headers = [
            { label: "Ticker", key: "symbol" },
            { label: "Company", key: "name" },
            { label: "Est. market cap", key: "mkt_cap_b", defaultAsc: false },
            { label: "Close", key: "price" },
            { label: "Genesis Line", key: "genesis" },
            { label: "% vs. line", key: "distance_pct", defaultAsc: false },
            { label: "History anchor", key: "anchor" },
        ];
        const renderRow = row => `<tr>
            <td><strong>${escapeHtml(row.symbol)}</strong></td>
            <td class="name-cell" title="${escapeHtml(row.name)}">${escapeHtml(row.name)}</td>
            <td class="num">${fmtCap(row.mkt_cap_b)}</td>
            <td class="num">${fmtPrice(row.price)}</td>
            <td class="num">${fmtPrice(row.genesis)}</td>
            ${pctCell(row.distance_pct)}
            <td>${escapeHtml(row.anchor)}</td>
        </tr>`;
        el.innerHTML = `
            <div class="card">
                <h2>Genesis Watch</h2>
                <p><strong>Last verified close: ${escapeHtml(date)}.</strong> ${data.length} within ±10% of their line, closest first. ${snapshot.screened} of ${snapshot.universe} tracked symbols checked. Refreshes after completed U.S. stock sessions, independently of the Full Scanner.</p>
                ${snapshot.unavailable?.length ? `<p>No verified bar: ${escapeHtml(snapshot.unavailable.join(", "))}.</p>` : ""}
                ${data.length ? "" : "<p>No eligible stocks closed within 10% of their line.</p>"}
                <details>
                    <summary>How the Genesis Line is calculated</summary>
                    <p>It’s an approximation of volume-weighted average price (VWAP) from the history anchor, using each session’s (high + low + close) ÷ 3 weighted by trading volume. The watch starts from the published research list and separately researched names, not the full market. The earliest retained or verified listing anchors can include older histories after mergers or symbol changes. Above the line is not a buy signal or proof of a recent reclaim.</p>
                    <p>Daily prices and volume: Yahoo Finance. Estimates use a $500M–$15B market-cap range and at least $5M median daily dollar volume over 20 sessions. Market caps are based on reference share counts, not live share totals.</p>
                </details>
                ${buildToolbar("genesis", data, headers)}
                <div class="table-wrap" role="region" aria-label="Genesis Watch results" tabindex="0">
                    <table id="genesis-table">
                        <thead><tr>${headers.map(h => `<th scope="col"><button type="button" class="multi-select-btn" data-genesis-sort="${h.key}">${h.label}</button></th>`).join("")}</tr></thead>
                        <tbody>${data.map(renderRow).join("")}</tbody>
                    </table>
                </div>
            </div>`;
        registerTab("genesis", data, "genesis-table", renderRow);
        const table = document.getElementById("genesis-table");
        makeSortable(table, data, "genesis", renderRow, headers);
        setupToolbar("genesis");
    }

    // === PULLBACKS & ENTRIES ===
    function renderPullbacks() {
        const el = document.getElementById("tab-pullbacks");
        const data = DATA.pullbacks;

        const headers = [
            { label: "Symbol", key: "symbol" },
            { label: "Name", key: "name" },
            { label: "Price", key: "price" },
            { label: "Mkt Cap", key: "mkt_cap_b", defaultAsc: false },
            { label: "Next FY P/E", key: "fwd_pe", defaultAsc: true },
            { label: "PEG", key: "peg", defaultAsc: true },
            { label: "Signal", key: "signal", filter: true },
            { label: "Rel Vol", key: "rel_vol" },
            { label: "Vol Quality", key: "vol_quality", filter: true },
            { label: "8W EMA", key: "ema8" },
            { label: "13W EMA", key: "ema13" },
            { label: "21W EMA", key: "ema21" },
            { label: "vs 8W%", key: "price_vs_8w" },
            { label: "vs 13W%", key: "price_vs_13w" },
            { label: "vs 21W%", key: "price_vs_21w" },
            { label: "1W Chg%", key: "chg_1w" },
        ];

        const renderRow = (s) => `
            <tr>
                <td><strong>${escapeHtml(s.symbol)}</strong></td>
                <td class="name-cell" title="${escapeHtml(s.name)}">${escapeHtml(s.name)}</td>
                <td class="num">${fmtPrice(s.price)}</td>
                <td class="num">${fmtCap(s.mkt_cap_b)}</td>
                <td class="num">${s.fwd_pe != null ? s.fwd_pe.toFixed(1) + '×' : '—'}</td>
                <td class="num">${s.peg != null ? s.peg.toFixed(2) + '×' : '—'}</td>
                <td>${signalBadge(s.signal)}</td>
                <td class="num">${(s.rel_vol || 0).toFixed(2)}x</td>
                <td>${volBadge(s.vol_quality)}</td>
                <td class="num">${fmtPrice(s.ema8)}</td>
                <td class="num">${fmtPrice(s.ema13)}</td>
                <td class="num">${fmtPrice(s.ema21)}</td>
                ${pctCell(s.price_vs_8w)}
                ${pctCell(s.price_vs_13w)}
                ${pctCell(s.price_vs_21w)}
                ${pctCell(s.chg_1w)}
            </tr>`;

        el.innerHTML = `
            <div class="card">
                <h2>Actionable Setups: Bullish Pullbacks to Weekly EMAs</h2>
                <p>Stocks with bullish EMA structure (8W > 13W > 21W) but price has pulled back &mdash; potential entry zones.</p>
                <div style="margin-top:0.5rem;padding:0.5rem 0.75rem;border:1px solid var(--border);border-radius:6px;background:var(--bg);font-size:0.78rem;line-height:1.6;">
                    <strong style="color:var(--text);">Volume Guide:</strong>
                    ${volBadge("Low Vol")} <span style="color:var(--text-dim);">&lt; 0.8x avg &mdash; orderly selling, higher quality entry</span>
                    <span style="margin:0 0.4rem;color:var(--border);">|</span>
                    ${volBadge("Normal Vol")} <span style="color:var(--text-dim);">0.8x&ndash;1.5x avg &mdash; neutral volume</span>
                    <span style="margin:0 0.4rem;color:var(--border);">|</span>
                    ${volBadge("High Vol")} <span style="color:var(--text-dim);">> 1.5x avg &mdash; potential institutional selling, use caution</span>
                </div>
            </div>
            <div class="card">
                <h3>${data.length} Setups Found</h3>
                ${buildToolbar("pullbacks", data, headers)}
                <div class="table-wrap">
                    <table id="pullbacks-table">
                        <thead><tr>${headers.map((h) => `<th>${h.label}</th>`).join("")}</tr></thead>
                        <tbody>${data.map(renderRow).join("")}</tbody>
                    </table>
                </div>
            </div>
        `;

        registerTab("pullbacks", data, "pullbacks-table", renderRow);
        makeSortable(document.getElementById("pullbacks-table"), data, "pullbacks", renderRow, headers);
        setupToolbar("pullbacks");
    }

    // === MOMENTUM LEADERS ===
    function renderMomentum() {
        const el = document.getElementById("tab-momentum");
        const data = DATA.momentum_leaders;

        const headers = [
            { label: "Symbol", key: "symbol" },
            { label: "Name", key: "name" },
            { label: "Price", key: "price" },
            { label: "Mkt Cap", key: "mkt_cap_b", defaultAsc: false },
            { label: "Next FY P/E", key: "fwd_pe", defaultAsc: true },
            { label: "PEG", key: "peg", defaultAsc: true },
            { label: "8W EMA", key: "ema8" },
            { label: "13W EMA", key: "ema13" },
            { label: "21W EMA", key: "ema21" },
            { label: "vs 21W%", key: "price_vs_21w", defaultAsc: false },
            { label: "8v13%", key: "ema8_vs_13", defaultAsc: false },
            { label: "13v21%", key: "ema13_vs_21", defaultAsc: false },
            { label: "Spread Score", key: "spread_score", defaultAsc: false },
            { label: "1W Chg%", key: "chg_1w" },
        ];

        const renderRow = (s) => `
            <tr>
                <td><strong>${escapeHtml(s.symbol)}</strong></td>
                <td class="name-cell" title="${escapeHtml(s.name)}">${escapeHtml(s.name)}</td>
                <td class="num">${fmtPrice(s.price)}</td>
                <td class="num">${fmtCap(s.mkt_cap_b)}</td>
                <td class="num">${s.fwd_pe != null ? s.fwd_pe.toFixed(1) + '×' : '—'}</td>
                <td class="num">${s.peg != null ? s.peg.toFixed(2) + '×' : '—'}</td>
                <td class="num">${fmtPrice(s.ema8)}</td>
                <td class="num">${fmtPrice(s.ema13)}</td>
                <td class="num">${fmtPrice(s.ema21)}</td>
                ${pctCell(s.price_vs_21w)}
                ${pctCell(s.ema8_vs_13)}
                ${pctCell(s.ema13_vs_21)}
                <td class="num pos">${fmt(s.spread_score)}</td>
                ${pctCell(s.chg_1w)}
            </tr>`;

        el.innerHTML = `
            <div class="card">
                <h2>Momentum Leaders: Strongest Full Bull Setups</h2>
                <p>Sorted by EMA Spread Score (8W vs 13W% + 13W vs 21W%). Larger spread describes greater separation between the EMAs; it does not measure acceleration.</p>
            </div>
            <div class="card">
                <h3>${data.length} Full Bull Stocks</h3>
                ${buildToolbar("momentum", data, headers)}
                <div class="table-wrap">
                    <table id="momentum-table">
                        <thead><tr>${headers.map((h) => `<th>${h.label}</th>`).join("")}</tr></thead>
                        <tbody>${data.map(renderRow).join("")}</tbody>
                    </table>
                </div>
            </div>
        `;

        registerTab("momentum", data, "momentum-table", renderRow);
        makeSortable(document.getElementById("momentum-table"), data, "momentum", renderRow, headers);
        setupToolbar("momentum");
    }

    // === BEAR LIST ===
    function renderBears() {
        const el = document.getElementById("tab-bears");
        const data = DATA.bear_list;

        const headers = [
            { label: "Symbol", key: "symbol" },
            { label: "Name", key: "name" },
            { label: "Price", key: "price" },
            { label: "Mkt Cap", key: "mkt_cap_b", defaultAsc: false },
            { label: "Next FY P/E", key: "fwd_pe", defaultAsc: true },
            { label: "PEG", key: "peg", defaultAsc: true },
            { label: "Signal", key: "signal", filter: true },
            { label: "8W EMA", key: "ema8" },
            { label: "13W EMA", key: "ema13" },
            { label: "21W EMA", key: "ema21" },
            { label: "vs 8W%", key: "price_vs_8w" },
            { label: "vs 21W%", key: "price_vs_21w" },
            { label: "1W Chg%", key: "chg_1w" },
        ];

        const renderRow = (s) => `
            <tr>
                <td><strong>${escapeHtml(s.symbol)}</strong></td>
                <td class="name-cell" title="${escapeHtml(s.name)}">${escapeHtml(s.name)}</td>
                <td class="num">${fmtPrice(s.price)}</td>
                <td class="num">${fmtCap(s.mkt_cap_b)}</td>
                <td class="num">${s.fwd_pe != null ? s.fwd_pe.toFixed(1) + '×' : '—'}</td>
                <td class="num">${s.peg != null ? s.peg.toFixed(2) + '×' : '—'}</td>
                <td>${signalBadge(s.signal)}</td>
                <td class="num">${fmtPrice(s.ema8)}</td>
                <td class="num">${fmtPrice(s.ema13)}</td>
                <td class="num">${fmtPrice(s.ema21)}</td>
                ${pctCell(s.price_vs_8w)}
                ${pctCell(s.price_vs_21w)}
                ${pctCell(s.chg_1w)}
            </tr>`;

        el.innerHTML = `
            <div class="card">
                <h2>Bear List: Stocks in Weekly Downtrend</h2>
                <p>Full Bear = Price &lt; 8W &lt; 13W &lt; 21W. Avoid longs, consider puts on rallies to EMA resistance.</p>
            </div>
            <div class="card">
                <h3>${data.length} Stocks in Full Bear</h3>
                ${buildToolbar("bears", data, headers)}
                <div class="table-wrap">
                    <table id="bears-table">
                        <thead><tr>${headers.map((h) => `<th>${h.label}</th>`).join("")}</tr></thead>
                        <tbody>${data.map(renderRow).join("")}</tbody>
                    </table>
                </div>
            </div>
        `;

        registerTab("bears", data, "bears-table", renderRow);
        makeSortable(document.getElementById("bears-table"), data, "bears", renderRow, headers);
        setupToolbar("bears");
    }

    // === BEST OPPORTUNITIES ===
    function renderOpportunities() {
        const el = document.getElementById("tab-opportunities");
        const data = DATA.best_opportunities || [];

        const headers = [
            { label: "Symbol", key: "symbol" },
            { label: "Name", key: "name" },
            { label: "Sector", key: "sector", filter: true },
            { label: "Price", key: "price" },
            { label: "Mkt Cap", key: "mkt_cap_b", defaultAsc: false },
            { label: "Next FY P/E", key: "fwd_pe", defaultAsc: true },
            { label: "PEG", key: "peg", defaultAsc: true },
            { label: "Trailing EPS Growth", key: "eps_growth_yoy_ttm", defaultAsc: false },
            { label: "Signal", key: "signal", filter: true },
            { label: "Analyst", key: "analyst", filter: true },
            { label: "vs 50D%", key: "pct_from_50" },
            { label: "vs 200D%", key: "pct_from_200" },
            { label: "YTD%", key: "chg_ytd" },
            { label: "1M Chg%", key: "chg_1m" },
        ];

        const renderRow = (s) => `
            <tr>
                <td><strong>${escapeHtml(s.symbol)}</strong></td>
                <td class="name-cell" title="${escapeHtml(s.name)}">${escapeHtml(s.name)}</td>
                <td>${escapeHtml(s.sector)}</td>
                <td class="num">${fmtPrice(s.price)}</td>
                <td class="num">${fmtCap(s.mkt_cap_b)}</td>
                <td class="num">${s.fwd_pe != null ? s.fwd_pe.toFixed(1) + '×' : '—'}</td>
                <td class="num">${s.peg != null ? s.peg.toFixed(2) + '×' : '—'}</td>
                <td class="num">${s.eps_growth_yoy_ttm != null ? s.eps_growth_yoy_ttm.toFixed(2) + '%' : '—'}</td>
                <td>${signalBadge(s.signal)}</td>
                <td>${escapeHtml(s.analyst)}</td>
                ${pctCell(s.pct_from_50)}
                ${pctCell(s.pct_from_200)}
                ${pctCell(s.chg_ytd)}
                ${pctCell(s.chg_1m)}
            </tr>`;

        el.innerHTML = `
            <div class="card">
                <h2>Valuation Screen</h2>
                <p>Filtered for: PEG &lt; 2.0, next-fiscal-year P/E &lt; 30, Market cap &ge; $50B, Analyst Buy or Strong Buy. PEG divides next-FY P/E by trailing year-over-year EPS growth. The growth column shows that source growth rate, not an implied forecast. Cyclical rebounds can make PEG unusually low; this screen is not an expected-return ranking.</p>
            </div>
            <div class="card">
                <h3>${data.length} Stocks</h3>
                ${buildToolbar("opportunities", data, headers)}
                <div class="table-wrap">
                    <table id="opportunities-table">
                        <thead><tr>${headers.map((h) => `<th>${h.label}</th>`).join("")}</tr></thead>
                        <tbody>${data.map(renderRow).join("")}</tbody>
                    </table>
                </div>
            </div>
        `;

        registerTab("opportunities", data, "opportunities-table", renderRow);
        makeSortable(document.getElementById("opportunities-table"), data, "opportunities", renderRow, headers);
        setupToolbar("opportunities");
    }

    // === OUTPERFORMERS ===
    function renderOutperformers() {
        const el = document.getElementById("tab-outperformers");
        const data = DATA.outperformers || [];

        if (!data.length) {
            el.innerHTML = `<div class="card"><h2>Outperformers</h2><p>No outperformer data available. Ensure the data pipeline includes YTD performance.</p></div>`;
            return;
        }

        const spy1w = data[0].spy_1w;
        const spyYtd = data[0].spy_ytd;

        const headers = [
            { label: "#", key: "_index" },
            { label: "Symbol", key: "symbol" },
            { label: "Name", key: "name" },
            { label: "Sector", key: "sector", filter: true },
            { label: "Price", key: "price" },
            { label: "Signal", key: "signal", filter: true },
            { label: "1W Chg%", key: "chg_1w" },
            { label: "SPY 1W%", key: "spy_1w" },
            { label: "1W Rel to SPY", key: "alpha_1w" },
            { label: "YTD Chg%", key: "chg_ytd" },
            { label: "SPY YTD%", key: "spy_ytd" },
            { label: "YTD Rel to SPY", key: "alpha_ytd" },
        ];

        const renderRow = (s, i) => `
            <tr>
                <td class="num">${(i != null ? i : data.indexOf(s)) + 1}</td>
                <td><strong>${escapeHtml(s.symbol)}</strong></td>
                <td class="name-cell" title="${escapeHtml(s.name)}">${escapeHtml(s.name)}</td>
                <td>${escapeHtml(s.sector)}</td>
                <td class="num">${fmtPrice(s.price)}</td>
                <td>${signalBadge(s.signal)}</td>
                ${pctCell(s.chg_1w)}
                <td class="num" style="color:var(--text);font-weight:700">${fmt(spy1w)}%</td>
                <td class="num" style="color:var(--green);font-weight:600">+${fmt(s.alpha_1w)}%</td>
                ${pctCell(s.chg_ytd)}
                <td class="num" style="color:var(--text);font-weight:700">${fmt(spyYtd)}%</td>
                <td class="num" style="color:var(--green);font-weight:600">+${fmt(s.alpha_ytd)}%</td>
            </tr>`;

        // Summary stats
        const avgAlpha1w = data.reduce((a, s) => a + s.alpha_1w, 0) / data.length;
        const avgAlphaYtd = data.reduce((a, s) => a + s.alpha_ytd, 0) / data.length;
        const topYtd = data.slice(0, 5).map(s => s.symbol).join(", ");

        el.innerHTML = `
            <div class="card">
                <h2>Outperformers: Beating SPY on 1W & YTD</h2>
                <p>Stocks outperforming SPY on both weekly and year-to-date basis. Alpha = stock return minus SPY return.</p>
                <div class="stat-row" style="margin-top:12px">
                    <div class="stat-box"><div class="stat-val">${data.length}</div><div class="stat-label">Stocks</div></div>
                    <div class="stat-box"><div class="stat-val" style="color:var(--green)">+${avgAlpha1w.toFixed(2)}%</div><div class="stat-label">Avg 1W Rel to SPY</div></div>
                    <div class="stat-box"><div class="stat-val" style="color:var(--green)">+${avgAlphaYtd.toFixed(2)}%</div><div class="stat-label">Avg YTD Rel to SPY</div></div>
                </div>
                <div style="margin-top:8px;font-size:0.75rem;color:var(--text-dim)">Top YTD: <strong>${escapeHtml(topYtd)}</strong> &middot; SPY 1W: ${fmt(spy1w)}% &middot; SPY YTD: ${fmt(spyYtd)}%</div>
            </div>
            <div class="card">
                <h3>${data.length} Outperformers</h3>
                ${buildToolbar("outperformers", data, headers)}
                <div class="table-wrap">
                    <table id="outperformers-table">
                        <thead><tr>${headers.map((h) => `<th>${h.label}</th>`).join("")}</tr></thead>
                        <tbody>${data.map(renderRow).join("")}</tbody>
                    </table>
                </div>
            </div>
        `;

        registerTab("outperformers", data, "outperformers-table", renderRow);
        makeSortable(document.getElementById("outperformers-table"), data, "outperformers", renderRow, headers);
        setupToolbar("outperformers");
    }

    // === SECTOR HEATMAP ===
    function renderSectors() {
        const el = document.getElementById("tab-sectors");
        const data = DATA.sector_heatmap;

        const maxNet = Math.max(...data.map((s) => Math.abs(s.net_score)), 1);

        const headers = [
            { label: "Sector", key: "sector" },
            { label: "# Stocks", key: "count" },
            { label: "Full Bull", key: "full_bull" },
            { label: "All Bullish", key: "all_bullish" },
            { label: "All Bearish", key: "all_bearish" },
            { label: "Pullbacks", key: "pullbacks" },
            { label: "Bull %", key: "bull_pct", defaultAsc: false },
            { label: "Bear %", key: "bear_pct", defaultAsc: false },
            { label: "Net Score", key: "net_score", defaultAsc: false },
            { label: "Avg vs 21W", key: "avg_vs_21w", defaultAsc: false },
            { label: "Avg vs 8W", key: "avg_vs_8w", defaultAsc: false },
            { label: "Strength", key: "net_score", defaultAsc: false },
        ];

        const renderRow = (s) => {
            const barWidth = Math.round(Math.abs(s.net_score) / maxNet * 100);
            const barClass = s.net_score >= 0 ? "bull" : "bear";
            const barSign = s.net_score >= 0 ? "+" : "";
            return `
                <tr>
                    <td><strong>${escapeHtml(s.sector)}</strong></td>
                    <td class="num">${s.count}</td>
                    <td class="num">${s.full_bull}</td>
                    <td class="num">${s.all_bullish}</td>
                    <td class="num">${s.all_bearish}</td>
                    <td class="num">${s.pullbacks}</td>
                    <td class="num pos">${fmt(s.bull_pct, 1)}%</td>
                    <td class="num neg">${fmt(s.bear_pct, 1)}%</td>
                    <td class="num ${colorClass(s.net_score)}">${barSign}${fmt(s.net_score, 1)}</td>
                    ${pctCell(s.avg_vs_21w)}
                    ${pctCell(s.avg_vs_8w)}
                    <td>
                        <span class="sector-bar ${barClass}" style="width:${barWidth}px"></span>
                        <span class="num ${colorClass(s.net_score)}" style="font-size:0.75rem"> ${barSign}${Math.round(s.net_score)}</span>
                    </td>
                </tr>`;
        };

        el.innerHTML = `
            <div class="card">
                <h2>Sector Heatmap: Weekly EMA Trend Distribution</h2>
                <p>Net Score = Bullish% - Bearish%. Higher = sector in stronger uptrend.</p>
            </div>
            <div class="card">
                <div class="table-wrap">
                    <table id="sectors-table">
                        <thead><tr>${headers.map((h) => `<th>${h.label}</th>`).join("")}</tr></thead>
                        <tbody>${data.map(renderRow).join("")}</tbody>
                    </table>
                </div>
            </div>
        `;

        makeSortable(document.getElementById("sectors-table"), data, "sectors", renderRow, headers);
    }

    // === CROSSOVER ALERTS ===
    function renderCrossovers() {
        const el = document.getElementById("tab-crossovers");
        const data = DATA.crossover_alerts;

        const headers = [
            { label: "Symbol", key: "symbol" },
            { label: "Name", key: "name" },
            { label: "Price", key: "price" },
            { label: "Signal", key: "signal", filter: true },
            { label: "8W EMA", key: "ema8" },
            { label: "13W EMA", key: "ema13" },
            { label: "21W EMA", key: "ema21" },
            { label: "8v13 Gap%", key: "gap_8_13" },
            { label: "13v21 Gap%", key: "gap_13_21" },
            { label: "Alert", key: "alert" },
        ];

        const renderRow = (s) => `
            <tr>
                <td><strong>${escapeHtml(s.symbol)}</strong></td>
                <td class="name-cell" title="${escapeHtml(s.name)}">${escapeHtml(s.name)}</td>
                <td class="num">${fmtPrice(s.price)}</td>
                <td>${signalBadge(s.signal)}</td>
                <td class="num">${fmtPrice(s.ema8)}</td>
                <td class="num">${fmtPrice(s.ema13)}</td>
                <td class="num">${fmtPrice(s.ema21)}</td>
                <td class="num">${fmt(s.gap_8_13)}%</td>
                <td class="num">${fmt(s.gap_13_21)}%</td>
                <td class="alert-text">${formatAlert(s.alert)}</td>
            </tr>`;

        el.innerHTML = `
            <div class="card">
                <h2>Crossover Proximity Alerts: EMAs Within 1.0% of Crossing</h2>
                <p>Stocks with weekly EMAs converging &mdash; potential trend change signals in 1-3 weeks.</p>
            </div>
            <div class="card">
                <h3>${data.length} Alerts</h3>
                ${buildToolbar("crossovers", data, headers)}
                <div class="table-wrap">
                    <table id="crossovers-table">
                        <thead><tr>${headers.map((h) => `<th>${h.label}</th>`).join("")}</tr></thead>
                        <tbody>${data.map(renderRow).join("")}</tbody>
                    </table>
                </div>
            </div>
        `;

        registerTab("crossovers", data, "crossovers-table", renderRow);
        makeSortable(document.getElementById("crossovers-table"), data, "crossovers", renderRow, headers);
        setupToolbar("crossovers");
    }

    // === DYNAMIC TABLE HEIGHT ===
    function sizeTableWraps() {
        document.querySelectorAll(".table-wrap").forEach((wrap) => {
            const rect = wrap.getBoundingClientRect();
            const available = window.innerHeight - rect.top - 24;
            if (available > 200) wrap.style.maxHeight = available + "px";
        });
    }
    window.addEventListener("resize", sizeTableWraps);

    // === SCROLL FADE DETECTION ===
    function setupScrollFade(root = document) {
        root?.querySelectorAll(".table-wrap").forEach((wrap) => {
            const check = () => {
                const atEnd = wrap.scrollLeft + wrap.clientWidth >= wrap.scrollWidth - 5;
                wrap.classList.toggle("scrolled-end", atEnd);
            };
            wrap.addEventListener("scroll", check);
            check();
        });
    }

    // === THEME TOGGLE ===
    function setupTheme() {
        if (window.DaveyTheme) window.DaveyTheme.init();
        else updateThemeIcon();
    }

    function updateThemeIcon() {
        const icon = document.getElementById("theme-icon");
        if (!icon) return;
        const theme = document.documentElement.getAttribute("data-theme");
        icon.textContent = theme === "light" ? "\u2600" : "\u263D";
    }

    // === START ===
    setupTheme();
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init, { once: true });
    } else {
        init();
    }
})();
