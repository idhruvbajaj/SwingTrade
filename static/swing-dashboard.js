(() => {
  const get = id => document.getElementById(id);
  const form = get('swing-form');
  const status = get('swing-status');
  const results = get('swing-results');
  const detail = get('swing-detail');
  const sector = get('swing-sector');
  const presets = {
    breakout:'Volume-backed breakout', pivot:'Near pivot', vcp:'Volatility contraction',
    darvas:'Darvas Box breakout', pullback:'Pullback and retest', stage2:'Stage 2 uptrend',
    relative:'Relative-strength leader', failed:'Failed breakout'
  };
  const filters = ['sector','preset','turnover','rs','volume','sort'];
  const text = value => escapeHtml(String(value ?? 'Not verified'));
  const money = value => value == null ? 'Not verified' : '₹' + fmt(value);
  const shortlistLimit = 10;
  const reviewLimit = 15;
  const storageKey = 'swingtrade.savedScreens.v1';
  const sectors = new Map();
  let rows = [], screen, verification, marketRefresh;
  let completed = false;
  let scannedSector = '';
  let scannedProvider = '';
  let saved = [];
  try { saved = JSON.parse(localStorage.getItem(storageKey) ?? '[]'); } catch {}
  if (!Array.isArray(saved)) saved = [];
  const preset = get('swing-preset');
  preset.add(new Option('Any matching setup', ''));
  for (const [name, label] of Object.entries(presets)) preset.add(new Option(label, name));

  const config = () => Object.fromEntries(filters.map(key => [key, get('swing-' + key).value]));
  function matches() {
    const filter = config();
    if (filter.sector !== scannedSector || scannedProvider !== providerPicker.value) return [];
    return rows.filter(row => row.close >= 20 && row.turnover >= Number(filter.turnover) &&
      (filter.rs === '' || row.excess_pp >= Number(filter.rs)) &&
      (filter.volume === '' || (row.volume_ratio != null && row.volume_ratio >= Number(filter.volume))) &&
      (filter.preset ? row.matches[filter.preset] : Object.keys(row.matches).length))
      .sort((a,b) => filter.sort === 'symbol' ? a.symbol.localeCompare(b.symbol) :
        (b[filter.sort] ?? -Infinity) - (a[filter.sort] ?? -Infinity) || a.symbol.localeCompare(b.symbol));
  }
  function drawResults() {
    const list = matches();
    get('swing-verify').disabled = !completed || !list.length || Boolean(verification);
    const headings = ['Stock','Setup','Close','Nifty excess (pp)','Volume','Turnover'];
    results.innerHTML = list.length ? `<table><thead><tr>${headings.map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${
      list.map(row => `<tr><th scope="row"><button type="button" data-symbol="${text(row.symbol)}">${text(row.symbol)}</button></th>
      <td>${text(Object.keys(row.matches).map(key => presets[key]).join(', '))}</td><td>${text(money(row.close))}</td>
      <td>${text(row.excess_pp)}</td><td>${text(row.volume_ratio == null ? null : row.volume_ratio + '×')}</td><td>${text(money(row.turnover))}</td></tr>`).join('')
    }</tbody></table>` : '<p class="hint">No matches to display.</p>';
  }
  function resetVerification() {
    verification?.abort();
    get('swing-shortlist').replaceChildren();
    get('swing-shortlist').hidden = true;
    get('swing-verification').textContent = '';
  }
  function updateSaved() {
    const menu = get('swing-saved');
    menu.replaceChildren(new Option('Choose a screen', ''), ...saved.map((entry,index) => new Option(entry.name, String(index))));
  }
  updateSaved();
  get('swing-save').onclick = () => {
    const filter = config();
    const name = [filter.sector || 'Nifty 500', presets[filter.preset] || 'All setups',
      filter.rs === '' ? '' : 'RS ' + filter.rs, filter.volume === '' ? '' : filter.volume + '× volume',
      '₹' + filter.turnover + ' turnover'].filter(Boolean).join(' · ');
    saved = [...saved.filter(entry => entry.name !== name), {name, filter}].slice(-20);
    try { localStorage.setItem(storageKey, JSON.stringify(saved)); }
    catch { status.textContent = 'Browser storage is unavailable.'; return; }
    updateSaved();
    status.textContent = 'Screen saved.';
  };
  get('swing-saved').onchange = event => {
    if (event.target.value === '') return;
    const entry = saved[Number(event.target.value)];
    if (!entry) return;
    for (const key of filters) {
      if (key === 'sector' && entry.filter.sector && ![...sector.options].some(option => option.value === entry.filter.sector)) {
        sector.add(new Option(entry.filter.sector, entry.filter.sector));
      }
      get('swing-' + key).value = entry.filter[key];
    }
    resetVerification();
    drawResults();
  };

  document.addEventListener('swingtrade:market-loaded', event => {
    marketRefresh = event.detail.generated_at;
    for (const row of event.detail.sectors) {
      sectors.set(row.sector, row);
      if (row.screenable && ![...sector.options].some(option => option.value === row.sector)) {
        sector.add(new Option(row.sector, row.sector));
      }
    }
  });
  get('sector-results').addEventListener('click', event => {
    const tile = event.target.closest('[data-sector]');
    if (!tile) return;
    sector.value = tile.dataset.sector;
    showTab(get('tab-scanner'), true);
    form.requestSubmit();
  });
  function refreshMarket() {
    const connected = providerPicker.value === 'angel' ? brokerHealth.angel_connected : brokerHealth.connected;
    if (connected && document.visibilityState === 'visible' &&
        (!marketRefresh || Date.now() - Date.parse(marketRefresh) > 15 * 60 * 1000)) {
      get('sector-refresh').click();
    }
  }
  // Broker sessions are browser-scoped. Refresh while a connected dashboard is open.
  const health = new MutationObserver(refreshMarket);
  health.observe(get('health'), {attributes:true});
  setInterval(refreshMarket, 60000);
  refreshMarket();

  for (const key of filters) get('swing-' + key).addEventListener('change', () => {
    resetVerification();
    detail.hidden = true;
    drawResults();
  });
  document.addEventListener('swingtrade:provider-change', () => {
    screen?.abort();
    resetVerification();
    rows = [];
    completed = false;
    marketRefresh = null;
    detail.hidden = true;
    get('swing-coverage').textContent = '';
    status.textContent = 'Broker changed. Run the screener again.';
    drawResults();
  });
  get('swing-stop').onclick = () => screen?.abort();
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (screen) return;
    resetVerification();
    const control = new AbortController();
    screen = control;
    scannedSector = sector.value;
    scannedProvider = providerPicker.value;
    completed = false;
    rows = [];
    detail.hidden = true;
    drawResults();
    get('swing-start').disabled = true;
    get('swing-stop').hidden = false;
    get('swing-coverage').textContent = '';
    status.textContent = 'Loading completed NSE sessions…';
    let offset = 0, checked = 0, unavailable = 0, asOf;
    try {
      do {
        const batch = await api('/api/scan/swing', {sector:scannedSector, offset, as_of:asOf}, control.signal);
        if (control.signal.aborted) break;
        asOf = batch.as_of;
        checked += batch.checked;
        unavailable += batch.unavailable;
        rows.push(...batch.results);
        offset = batch.next_offset;
        status.textContent = `${checked}/${batch.total} checked · ${unavailable} unavailable · ${asOf} · ${batch.source} · SEI unavailable`;
        drawResults();
      } while (offset !== null && !control.signal.aborted);
      completed = !control.signal.aborted;
      if (completed && scannedSector && !unavailable && rows.length) {
        const above = rows.filter(row => row.above_dma50).length;
        const volume = rows.reduce((sum,row) => sum + row.volume, 0);
        const average = rows.reduce((sum,row) => sum + row.average_volume, 0);
        get('swing-coverage').textContent = `${above}/${rows.length} constituents above 50 DMA · Sector share volume ${average ? (volume / average).toFixed(2) + '× prior 20-session average' : 'not verified'}`;
      }
    } catch (error) {
      if (!control.signal.aborted) status.textContent = error.message;
    } finally {
      if (control.signal.aborted) status.textContent = 'Scan stopped. Results are partial.';
      screen = null;
      get('swing-start').disabled = false;
      get('swing-stop').hidden = true;
      drawResults();
    }
  });

  results.addEventListener('click', event => {
    const button = event.target.closest('[data-symbol]');
    if (!button) return;
    const row = rows.find(candidate => candidate.symbol === button.dataset.symbol);
    if (!row) return;
    const index = sectors.get(scannedSector);
    const statusLabel = row.matches.failed ? 'Avoid · failed breakout' :
      row.matches.breakout ? 'Breakout candidate' : row.matches.pullback ? 'Pullback candidate' : 'Watchlist';
    detail.hidden = false;
    detail.innerHTML = `<h3>${text(row.symbol)} · ${text(row.company)}</h3>
      <p>${text(statusLabel)} · ${text(row.date)} · Close ${text(money(row.close))} · Nifty excess ${text(row.excess_pp)} pp</p>
      <p>${index?.as_of === row.date ? `${text(index.index)} 1-month return ${text(index.returns[21])}%` : 'Sector comparison unavailable'}</p>
      <canvas class="advanced-chart" height="150" role="img" aria-label="Last 40 completed closing prices"></canvas>
      <ul>${Object.values(row.matches).map(reason => `<li>${text(reason)}</li>`).join('')}</ul>
      <div class="action-row"><button type="button" data-action="research">Open equity research</button>
      <button type="button" data-action="save">Save to watchlist</button><button type="button" data-action="backtest">Backtest</button></div>`;
    const canvas = detail.querySelector('canvas');
    const context = canvas.getContext('2d');
    canvas.width = Math.max(240, canvas.clientWidth);
    const prices = row.chart;
    const min = Math.min(...prices), max = Math.max(...prices);
    context.strokeStyle = getComputedStyle(canvas).getPropertyValue('--accent').trim();
    context.lineWidth = 2;
    context.beginPath();
    prices.forEach((price, i) => {
      const x = 4 + i * (canvas.width - 8) / (prices.length - 1);
      const y = 142 - (price - min) / (max - min || 1) * 134;
      if (i === 0) context.moveTo(x,y); else context.lineTo(x,y);
    });
    context.stroke();
    detail.querySelector('[data-action="research"]').onclick = () => {
      get('research-symbol').value = row.symbol;
      get('research-company').value = row.company;
      get('research-exchange').value = 'NSE';
      get('research-horizon').value = 'swing';
      get('research-sector-index').value = /^Nifty [A-Za-z0-9 &-]+$/.test(index?.index ?? '') ? index.index : '';
      showTab(get('tab-research'), true);
      get('research-form').requestSubmit();
    };
    detail.querySelector('[data-action="save"]').onclick = () =>
      document.dispatchEvent(new CustomEvent('swingtrade:save-symbol', {detail:row.symbol}));
    detail.querySelector('[data-action="backtest"]').onclick = () => openReversalBacktest(row.symbol, 'NSE', 'all');
    detail.focus();
  });

  get('swing-verify').onclick = async () => {
    const leading = matches().filter(row => !row.matches.failed)
      .sort((a,b) => b.excess_pp - a.excess_pp).slice(0, reviewLimit);
    const message = get('swing-verification');
    const shortlist = get('swing-shortlist');
    const control = new AbortController();
    verification = control;
    drawResults();
    shortlist.replaceChildren();
    shortlist.hidden = true;
    const verified = [];
    let failures = 0;
    try {
      for (const [i, row] of leading.entries()) {
        message.textContent = `Checking evidence ${i + 1}/${leading.length}…`;
        try {
          const report = await api('/api/scan/advanced/detail', {symbol:row.symbol, exchange:'NSE'}, control.signal);
          if (control.signal.aborted) return;
          const recommendation = report.recommendation;
          if (report.fully_verified && recommendation.qualified && recommendation.plan?.reward_risk >= 2 &&
              report.checks.technical.evidence.daily?.as_of === row.date) {
            verified.push({row, report});
          }
        } catch (error) {
          if (control.signal.aborted) return;
          failures++;
        }
      }
      const qualified = verified.sort((a,b) => b.report.scores.total - a.report.scores.total || a.row.symbol.localeCompare(b.row.symbol)).slice(0, shortlistLimit);
      message.textContent = `${qualified.length} verified setups from ${leading.length} reviewed matches · ${failures} report errors.`;
      shortlist.hidden = !qualified.length;
      shortlist.innerHTML = qualified.map(({row,report}) => {
        const {plan, decision} = report.recommendation;
        const label = {'BUY':'Buy now','STRONG BUY':'Buy now','WAIT FOR BREAKOUT':'Buy on breakout','WAIT FOR PULLBACK':'Buy on pullback'}[decision] ?? decision;
        const upcoming = (report.checks.news.evidence.articles ?? [])
          .filter(item => item.classification === 'Official disclosure' && item.event_date > row.date)
          .sort((a,b) => a.event_date.localeCompare(b.event_date)).slice(0,3);
        const events = upcoming.length ? upcoming.map(item => `${item.event_date} · ${item.title} · ${item.source}`).join(' / ') : 'No upcoming event verified';
        return `<li><p><strong>${text(row.symbol)} · ${text(label)}</strong> · ${text(report.scores.total)}/100<br>
          Entry ${text(money(plan.entry_low))}–${text(money(plan.entry_high))} · Stop ${text(money(plan.stop))} · Targets ${text(money(plan.target1))}, ${text(money(plan.target2))}
          · ${text(plan.reward_risk)}:1 · ${text(plan.holding_sessions)} sessions · ${text(row.date)}<br>${text(events)}</p></li>`;
      }).join('');
    } finally {
      verification = null;
      drawResults();
    }
  };
})();
