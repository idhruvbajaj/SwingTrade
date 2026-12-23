(() => {
  const $ = id => document.getElementById(id), KEY = 'swingtrade.signals.v1';
  const names = {breakout:'Breakout', pivot:'Near pivot', vcp:'VCP', darvas:'Darvas box', pullback:'Pullback', stage2:'Stage 2', relative:'RS leader', failed:'Failed breakout'};
  let items = {}, pill = 'All', sort = 'symbol', dir = 1, busy = false, offset = 0, asOf, error = '', progress = '';
  try { items = JSON.parse(localStorage.getItem(KEY)) || {}; } catch {}
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(items)); } catch {} };
  const n = v => v == null || !isFinite(v) ? '—' : v.toLocaleString('en-IN', {maximumFractionDigits: 2});
  const tone = v => v > 0 ? 'up' : v < 0 ? 'down' : '';
  const setup = r => r.matches.map(k => names[k] || k).join(', ');
  const bull = r => !r.matches.includes('failed');
  const view = r => ({...r, rr: bull(r) ? (r.target - r.entry) / (r.entry - r.stop) : null,
    chg: r.ltp ? (r.ltp / r.entry - 1) * 100 : null, status: bull(r) ? r.status : 'Bearish'});

  function kpis() {
    const all = Object.values(items), scan = all.filter(r => r.seen === asOf);
    let book = {};
    // Same storage that portfolio.js uses for the journal.
    for (const k of Object.keys(localStorage)) try {
      const v = JSON.parse(localStorage.getItem(k)); if (v?.journal && v?.holdings) book = v;
    } catch {}
    const trades = book.journal || [], pnl = trades.map(t => (t.exit - t.entry) * t.qty - t.costs);
    const net = pnl.reduce((a, b) => a + b, 0);
    const capital = (book.holdings || []).reduce((a, h) => a + ((h.qty ?? h.quantity) * (h.average ?? h.entry) || 0), 0);
    const breadth = scan.length ? scan.filter(r => r.above).length * 100 / scan.length : null;
    $('kpis').innerHTML = [
      ['Active setups', all.filter(r => bull(r) && r.status === 'Active').length, asOf ? 'Session ' + asOf : 'Run a scan'],
      ['Matches above 50-day average', breadth == null ? '—' : n(breadth) + '%', 'Among scan matches, not the whole market'],
      ['Journal win rate', trades.length ? n(pnl.filter(p => p > 0).length * 100 / trades.length) + '%' : '—', `<span class="${tone(net)}">Net ₹${n(net)}</span>`],
      ['Deployed capital', capital ? '₹' + n(capital) : '—', 'From saved holdings']
    ].map(([a, b, c]) => `<div>${a}<b>${b}</b><small>${c}</small></div>`).join('');
  }
  function draw() {
    const q = $('d-q').value.trim().toLowerCase(), mode = $('d-view').value;
    const rows = Object.values(items).map(view).filter(r =>
      (mode === 'watch' ? r.star : mode === 'active' ? r.status === 'Active' : true) &&
      (r.symbol + ' ' + setup(r)).toLowerCase().includes(q) &&
      (pill === 'All' || pill === 'Bullish' && bull(r) || pill === 'Active' && r.status === 'Active' || pill === 'High R:R' && r.rr >= 2.5))
      .sort((a, b) => dir * (typeof a[sort] === 'string' ? a[sort].localeCompare(b[sort]) : (a[sort] ?? -1e12) - (b[sort] ?? -1e12)));
    const cols = [['symbol','Symbol'],['setup','Setup'],['entry','Entry'],['target','Target'],['stop','Stop loss'],['rr','R:R'],['ltp','LTP'],['chg','Since entry'],['status','Status']];
    const skeleton = busy && !rows.length ? '<div class="skel"></div>'.repeat(6) : '';
    $('d-table').innerHTML = skeleton || (rows.length ? `<table><thead><tr>${cols.map(([k, l]) => `<th><button data-sort="${k}">${l}${sort === k ? dir > 0 ? ' ↑' : ' ↓' : ''}</button></th>`).join('')}</tr></thead><tbody>${rows.map(r =>
      `<tr data-s="${escapeHtml(r.symbol)}" tabindex="0"><td><b>${escapeHtml(r.symbol)}</b></td><td>${escapeHtml(setup(r))}</td><td>${n(r.entry)}</td><td class="up">${bull(r) ? n(r.target) : '—'}</td><td class="down">${bull(r) ? n(r.stop) : '—'}</td><td>${n(r.rr)}</td><td>${n(r.ltp)}</td><td class="${tone(r.chg)}">${r.chg == null ? '—' : n(r.chg) + '%'}</td><td class="${r.status === 'Hit target' ? 'up' : r.status === 'Active' ? '' : 'down'}">${r.status}</td></tr>`).join('')}</tbody></table>`
      : '<p>No signals here. Run a scan, or change the view or filter.</p>');
    $('d-msg').innerHTML = error ? `<div class="err">${escapeHtml(error)} <button id="d-retry">Retry</button></div>` : progress;
    $('d-pills').innerHTML = ['All','Bullish','Active','High R:R'].map(p => `<button aria-pressed="${p === pill}">${p}</button>`).join('');
    $('d-scan').disabled = busy; kpis();
  }
  async function quotes() {
    const symbols = Object.keys(items);
    for (let i = 0; i < symbols.length; i += 50) {
      const data = await api('/api/portfolio/quotes', {listings: symbols.slice(i, i + 50).map(symbol => ({symbol, exchange:'NSE'}))});
      for (const q of data.quotes) {
        const r = items[q.symbol]; if (!r) continue;
        r.ltp = q.price;
        if (r.status === 'Active' && bull(r)) r.status = q.price >= r.target ? 'Hit target' : q.price <= r.stop ? 'Stopped out' : 'Active';
      }
    }
    save();
  }
  async function scan() {
    if (busy) return;
    busy = true; error = ''; draw();
    try {
      do {
        const batch = await api('/api/scan/swing', {sector:'', offset, ...(offset ? {as_of: asOf} : {})});
        asOf = batch.as_of;
        for (const row of batch.results) {
          const matches = Object.keys(row.matches), old = items[row.symbol];
          if (!matches.length) continue;
          const keep = old && old.status === 'Active' && !matches.includes('failed');
          items[row.symbol] = {symbol: row.symbol, company: row.company, matches, notes: Object.values(row.matches),
            entry: keep ? old.entry : row.close, stop: keep ? old.stop : row.stop, target: keep ? old.target : row.target,
            status: 'Active', star: old?.star, ltp: old?.ltp, above: row.above_dma50, seen: asOf};
          items[row.symbol].setup = setup(items[row.symbol]);
        }
        offset = batch.next_offset || 0;
        progress = offset ? `Scanning ${offset} of ${batch.total}…` : `Scan complete for ${asOf}.`;
        save(); draw();
      } while (offset);
      await quotes();
    } catch (e) { error = e.message; if (/session changed/.test(error)) offset = 0; }
    busy = false; draw();
  }
  function open(symbol) {
    const r = view(items[symbol]), d = $('d-drawer');
    d.innerHTML = `<h2>${escapeHtml(symbol)}</h2><p>${escapeHtml(r.company || '')}</p><p>Entry ₹${n(r.entry)}</p>${bull(r) ? `<p class="up">Target ₹${n(r.target)}</p><p class="down">Stop ₹${n(r.stop)}</p>` : ''}<ul>${r.notes.map(t => `<li>${escapeHtml(t)}</li>`).join('')}</ul><p><a href="https://www.tradingview.com/chart/?symbol=NSE:${encodeURIComponent(symbol)}" target="_blank" rel="noopener">Open chart</a></p><button data-star>${r.star ? 'Remove from' : 'Add to'} watchlist</button> <button data-close>Close</button>`;
    d.onclick = e => {
      if (e.target.hasAttribute('data-star')) { items[symbol].star = !items[symbol].star; save(); d.close(); draw(); }
      if (e.target.hasAttribute('data-close')) d.close();
    };
    d.showModal();
  }
  $('d-q').oninput = draw; $('d-view').onchange = draw; $('d-scan').onclick = () => { offset = 0; scan(); };
  $('d-pills').onclick = e => { if (e.target.matches('button')) { pill = e.target.textContent; draw(); } };
  $('d-msg').onclick = e => { if (e.target.id === 'd-retry') scan(); };
  $('d-table').onclick = e => {
    const b = e.target.closest('[data-sort]'), tr = e.target.closest('[data-s]');
    if (b) { dir = sort === b.dataset.sort ? -dir : 1; sort = b.dataset.sort; draw(); } else if (tr) open(tr.dataset.s);
  };
  $('d-table').onkeydown = e => { if (e.key === 'Enter' && e.target.dataset.s) open(e.target.dataset.s); };
  setInterval(() => {
    if (!busy && !document.hidden && brokerHealth[providerPicker.value === 'angel' ? 'angel_connected' : 'connected'] && Object.keys(items).length)
      quotes().then(() => { error = ''; draw(); }).catch(e => { error = e.message; draw(); });
  }, 60000);
  showTab($('tab-dash'), false, false); draw();
})();
