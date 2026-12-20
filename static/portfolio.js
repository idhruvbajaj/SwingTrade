(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const key = 'swingtrade.portfolio.v1';
  const state = {lists: [], holdings: [], rules: [], inbox: [], journal: [], backtests: {}};
  try { Object.assign(state, JSON.parse(localStorage.getItem(key)) ?? {}); } catch {}
  const quotes = new Map();
  const listingKey = ({exchange, symbol}) => `${exchange}:${symbol}`;
  const normalize = value => value.trim().toUpperCase();
  const validSymbol = value => /^[A-Z0-9][A-Z0-9&._-]{0,23}$/.test(value);
  const rupees = value => value == null ? 'Unavailable' : `₹${fmt(value)}`;
  const uid = () => crypto.randomUUID();
  const strategyNames = {trend_pullback:'High Win-Rate Trend Pullback', trend_following:'Trend Following',
    support_pullback:'Support-Based Pullback', breakout:'Breakout Trading', combined:'Combined Strategy', bullish_reversal:'Bullish Reversal'};
  const currentTime = value => {
    if (value == null || value === '') return null;
    const date = new Date(/^\d+$/.test(String(value)) ? Number(value) : value);
    return Number.isFinite(date.getTime()) ? date : null;
  };
  const showTime = value => currentTime(value)?.toLocaleString('en-IN', {timeZone:'Asia/Kolkata', dateStyle:'medium', timeStyle:'medium'}) ?? 'Time unavailable';

  function save() {
    try { localStorage.setItem(key, JSON.stringify(state)); }
    catch { $('portfolio-message').textContent = 'Browser storage is unavailable. Changes may be lost on reload.'; }
  }

  function action(label, run) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.addEventListener('click', run);
    return button;
  }

  function item(title, description, ...buttons) {
    const li = document.createElement('li');
    const heading = document.createElement('strong');
    const detail = document.createElement('div');
    heading.textContent = title;
    detail.className = 'hint';
    detail.textContent = description;
    li.append(heading, detail);
    if (buttons.length) {
      const controls = document.createElement('div');
      controls.className = 'action-row';
      controls.append(...buttons);
      li.append(controls);
    }
    return li;
  }

  function remove(collection, id, render) {
    state[collection] = state[collection].filter(entry => entry.id !== id);
    save();
    render();
  }

  function scanList(list) {
    showTab($('tab-scanner'), true);
    $('watchlist-symbols').value = list.symbols.join(', ');
    $('watchlist-symbols').dispatchEvent(new Event('input'));
    if (isPagesPreview) {
      $('watchlist-status').textContent = 'Open the live dashboard to scan this watchlist.';
      return;
    }
    if ($('watchlist-button').disabled) return;
    $('watchlist-form').requestSubmit();
  }

  function renderLists() {
    $('saved-lists').replaceChildren(...state.lists.map(list => item(list.name, list.symbols.join(', '),
      action('Scan', () => scanList(list)),
      action('Edit', () => { $('list-name').value = list.name; $('list-symbols').value = list.symbols.join(', '); $('list-name').focus(); }),
      action('Remove', () => remove('lists', list.id, renderLists)))));
  }

  function updateList(name, symbols) {
    const existing = state.lists.find(list => list.name.toLowerCase() === name.toLowerCase());
    if (existing) Object.assign(existing, {name, symbols});
    else state.lists.push({id:uid(), name, symbols});
    save();
    renderLists();
  }

  $('save-list-form').addEventListener('submit', event => {
    event.preventDefault();
    const name = $('list-name').value.trim();
    const symbols = [...new Set(normalize($('list-symbols').value).split(/[\s,]+/).filter(Boolean))];
    if (!name || !symbols.length || symbols.length > 10 || symbols.some(symbol => !validSymbol(symbol))) {
      $('portfolio-message').textContent = 'Enter a name and 1 to 10 valid symbols.';
      return;
    }
    updateList(name, symbols);
    $('portfolio-message').textContent = `Saved ${name}.`;
    event.target.reset();
  });

  let analysis;
  document.addEventListener('swingtrade:analysis', event => { analysis = event.detail; });
  function addToWatchlist(symbol) {
    if (!symbol || !validSymbol(symbol)) return;
    const current = state.lists.find(list => list.name.toLowerCase() === 'my watchlist');
    const symbols = [...new Set([...(current?.symbols ?? []), symbol])];
    showTab($('tab-portfolio'), true);
    if (symbols.length > 10) {
      $('portfolio-message').textContent = 'My watchlist is full. Remove a symbol or save another list.';
      return;
    }
    updateList(current?.name ?? 'My watchlist', symbols);
    $('portfolio-message').textContent = `${symbol} saved to My watchlist.`;
  }
  $('add-analysis-watchlist').addEventListener('click', () => addToWatchlist(analysis?.symbol));
  document.addEventListener('swingtrade:save-symbol', event => addToWatchlist(event.detail));

  let holdingsRequest = 0;
  const brokerHoldingsButton = $('load-broker-holdings');
  const brokerHoldingsList = $('broker-holdings-list');
  const brokerHoldingsStatus = $('broker-holdings-status');

  function resetBrokerHoldings() {
    holdingsRequest++;
    brokerHoldingsButton.disabled = false;
    brokerHoldingsButton.textContent = `Load ${candleProviderLabel()} holdings`;
    brokerHoldingsStatus.textContent = '';
    brokerHoldingsList.replaceChildren();
  }

  brokerHoldingsButton.addEventListener('click', async () => {
    if (isPagesPreview) {
      brokerHoldingsStatus.textContent = 'Open the live dashboard and connect your broker to load holdings.';
      return;
    }
    const request = ++holdingsRequest;
    brokerHoldingsList.replaceChildren();
    brokerHoldingsButton.disabled = true;
    brokerHoldingsStatus.textContent = `Loading ${candleProviderLabel()} holdings…`;
    try {
      const data = await api('/api/portfolio/broker-holdings', {});
      if (request !== holdingsRequest) return;
      brokerHoldingsStatus.textContent = data.holdings.length
        ? `${data.broker} · ${data.holdings.length} holdings · Fetched ${showTime(data.refreshed_at)} IST`
        : `No holdings were returned by ${data.broker}.`;
      brokerHoldingsList.replaceChildren(...data.holdings.map(holding => {
        const title = [holding.symbol, holding.exchange, holding.company && holding.company !== holding.symbol ? holding.company : null].filter(Boolean).join(' · ');
        const pending = holding.pending_quantity > 0 ? ` · T+1 quantity: ${fmt(holding.pending_quantity)}` : '';
        return item(title, `Quantity: ${fmt(holding.quantity)}${pending} · Average cost: ${rupees(holding.average_price)} · Last price: ${rupees(holding.last_price)} · Broker P&L: ${rupees(holding.pnl)}`);
      }));
    } catch (error) {
      if (request === holdingsRequest) brokerHoldingsStatus.textContent = error.message;
    } finally {
      if (request === holdingsRequest) brokerHoldingsButton.disabled = false;
    }
  });
  document.addEventListener('swingtrade:provider-change', resetBrokerHoldings);
  resetBrokerHoldings();

  function renderHoldings() {
    const value = state.holdings.reduce((sum, entry) => sum + (quotes.get(entry.id)?.price ?? 0) * entry.qty, 0);
    const covered = state.holdings.filter(entry => quotes.has(entry.id)).length;
    const allCovered = covered === state.holdings.length && covered > 0;
    const pnl = state.holdings.reduce((sum, entry) => {
      const quote = quotes.get(entry.id);
      return sum + (quote ? (quote.price - entry.cost) * entry.qty : 0);
    }, 0);
    const stopCount = state.holdings.filter(entry => quotes.has(entry.id) && entry.stop != null).length;
    const stopExposure = state.holdings.reduce((sum, entry) => {
      const quote = quotes.get(entry.id);
      return sum + (quote && entry.stop != null ? Math.max(0, quote.price - entry.stop) * entry.qty : 0);
    }, 0);
    $('holding-totals').innerHTML = covered ? `<div class="rows">${[
      pair('Quotes available', `${covered}/${state.holdings.length}`), pair('Quoted market value', rupees(value)),
      pair('Quoted unrealised P&L', rupees(pnl)), pair(`Planned stop exposure (${stopCount} priced)`, stopCount ? rupees(stopExposure) : 'Unavailable')
    ].join('')}</div>` : '';
    $('holdings-list').replaceChildren(...state.holdings.map(entry => {
      const quote = quotes.get(entry.id);
      const current = quote ? quote.price * entry.qty : null;
      const loss = quote && entry.stop != null ? Math.max(0, quote.price - entry.stop) * entry.qty : null;
      const stopStatus = quote && entry.stop != null && quote.price <= entry.stop ? ' · At or below planned stop' : '';
      const metrics = quote ? `Market value ${rupees(current)} · P&L ${rupees(current - entry.cost * entry.qty)} · Allocation ${allCovered && value > 0 ? fmt(current / value * 100) + '%' : 'Unavailable'} · Stop exposure ${rupees(loss)}${stopStatus} · ${quote.source} · ${showTime(quote.trade_time ?? quote.time)} IST` : 'Refresh for a quote.';
      return item(`${entry.symbol} · ${entry.exchange}`, `${entry.qty} shares at ${rupees(entry.cost)} · Stop ${rupees(entry.stop)} · ${metrics}`,
        action('Edit', () => {
          for (const [id, field] of [['symbol','symbol'],['exchange','exchange'],['qty','qty'],['cost','cost'],['stop','stop']]) $('portfolio-' + id).value = entry[field] ?? '';
          $('portfolio-symbol').focus();
        }), action('Remove', () => {quotes.delete(entry.id); remove('holdings', entry.id, renderHoldings);}));
    }));
  }

  $('holding-form').addEventListener('submit', event => {
    event.preventDefault();
    const symbol = normalize($('portfolio-symbol').value);
    const exchange = $('portfolio-exchange').value;
    if (!validSymbol(symbol)) { $('portfolio-status').textContent = 'Enter a valid stock symbol.'; return; }
    const data = {symbol, exchange, id:listingKey({symbol, exchange}), qty:$('portfolio-qty').valueAsNumber,
      cost:$('portfolio-cost').valueAsNumber, stop:$('portfolio-stop').value ? $('portfolio-stop').valueAsNumber : null};
    const existing = state.holdings.find(entry => entry.id === data.id);
    if (!existing && state.holdings.length >= 50) { $('portfolio-status').textContent = 'Holdings are limited to 50 listings.'; return; }
    if (existing) Object.assign(existing, data);
    else state.holdings.push(data);
    save();
    renderHoldings();
    $('portfolio-status').textContent = 'Holding saved.';
    event.target.reset();
  });

  async function getQuotes(listings) {
    const data = await api('/api/portfolio/quotes', {listings:listings.map(({symbol,exchange}) => ({symbol, exchange}))});
    return data.quotes;
  }

  $('refresh-portfolio').addEventListener('click', async () => {
    if (isPagesPreview || !state.holdings.length) {
      $('portfolio-status').textContent = isPagesPreview ? 'Open the live dashboard for broker prices.' : 'Add a holding first.';
      return;
    }
    const button = $('refresh-portfolio');
    button.disabled = true;
    $('portfolio-status').textContent = 'Refreshing broker prices…';
    try {
      const prices = await getQuotes(state.holdings);
      quotes.clear();
      for (const quote of prices) quotes.set(listingKey(quote), quote);
      renderHoldings();
      $('portfolio-status').textContent = `${prices.length} quotes returned. Stop exposure excludes gap risk and costs.`;
    } catch (error) { $('portfolio-status').textContent = error.message; }
    finally { button.disabled = false; }
  });

  function renderAlerts() {
    $('alert-rules').replaceChildren(...state.rules.map(rule => item(`${rule.symbol} · ${rule.exchange}`,
      rule.type === 'event' ? 'Corporate actions within 7 days'
        : `Crosses ${rule.type} ${rupees(rule.level)} · ${rule.fired ? 'Triggered' : 'Watching'}`,
      action('Remove', () => remove('rules', rule.id, renderAlerts)))));
    $('alert-inbox').replaceChildren(...state.inbox.map(alert => item(alert.message, alert.detail)));
  }

  const notifyButton = $('enable-alert-notifications');
  const canNotify = !isPagesPreview && 'Notification' in window && 'serviceWorker' in navigator;
  notifyButton.hidden = !canNotify || (state.deviceAlerts === true && Notification.permission === 'granted');
  notifyButton.addEventListener('click', async () => {
    try {
      const permission = await Notification.requestPermission();
      if (permission === 'granted') {
        state.deviceAlerts = true;
        notifyButton.hidden = true;
        save();
        $('alert-status').textContent = 'Device notifications are enabled while the app is checking alerts.';
      } else {
        $('alert-status').textContent = 'Device notifications are unavailable. Check the alert inbox.';
      }
    } catch {
      $('alert-status').textContent = 'Device notifications are unavailable. Check the alert inbox.';
    }
  });

  function addAlert(message, detail) {
    state.inbox.unshift({message, detail});
    state.inbox = state.inbox.slice(0, 100);
    if (canNotify && state.deviceAlerts && Notification.permission === 'granted') {
      navigator.serviceWorker.getRegistration()
        .then(registration => registration?.showNotification(message, {body:detail, icon:'/static/icon-192.png?v=glass'}))
        .catch(() => {});
    }
  }

  $('alert-type').addEventListener('change', () => {
    const event = $('alert-type').value === 'event';
    $('alert-price').parentElement.hidden = event;
    $('alert-price').required = !event;
    $('alert-price').disabled = event;
  });

  $('alert-form').addEventListener('submit', event => {
    event.preventDefault();
    const symbol = normalize($('alert-symbol').value);
    if (!validSymbol(symbol) || state.rules.length >= 20) {
      $('alert-status').textContent = 'Enter a valid symbol and keep at most 20 alerts.';
      return;
    }
    const type = $('alert-type').value;
    state.rules.push({id:uid(), symbol, exchange:$('alert-exchange').value, type,
      level:type === 'event' ? null : $('alert-price').valueAsNumber, previous:null, lastTime:null, seen:[]});
    save();
    renderAlerts();
    $('alert-status').textContent = 'Alert saved.';
    event.target.reset();
    $('alert-type').dispatchEvent(new Event('change'));
  });

  let checkingAlerts = false;
  const dayKey = date => new Intl.DateTimeFormat('en-CA', {timeZone:'Asia/Kolkata', year:'numeric',month:'2-digit',day:'2-digit'}).format(date);
  async function checkAlerts(manual = false) {
    if (checkingAlerts || !state.rules.length || isPagesPreview) return;
    if (!manual && (document.hidden || $('health').dataset.connected !== 'true')) return;
    checkingAlerts = true;
    const active = state.rules.filter(rule => rule.type !== 'event' && !rule.fired);
    const eventRules = state.rules.filter(rule => rule.type === 'event' &&
      (manual || !rule.lastCheck || Date.now() - rule.lastCheck > 15 * 60 * 1000));
    const warnings = [];
    const button = $('check-alerts');
    button.disabled = true;
    try {
      if (active.length) {
        try {
          const unique = [...new Map(active.map(rule => [listingKey(rule), rule])).values()];
          const latest = new Map((await getQuotes(unique)).map(quote => [listingKey(quote), quote]));
          if (latest.size < unique.length) warnings.push('Some price quotes were unavailable.');
          for (const rule of active) {
            const quote = latest.get(listingKey(rule));
            const time = currentTime(quote?.trade_time ?? quote?.time)?.getTime();
            if (!time || (rule.lastTime != null && time <= rule.lastTime)) continue;
            const crossed = rule.previous != null && (rule.type === 'above'
              ? rule.previous < rule.level && quote.price >= rule.level
              : rule.previous > rule.level && quote.price <= rule.level);
            if (crossed && state.rules.some(item => item.id === rule.id)) {
              addAlert(`${rule.exchange}:${rule.symbol} crossed ${rule.type} ${rupees(rule.level)}`,
                `${rupees(quote.price)} · ${quote.source} · ${showTime(time)} IST`);
              rule.fired = true;
            }
            rule.previous = quote.price;
            rule.lastTime = time;
          }
        } catch (error) { warnings.push(error.message); }
      }
      const today = dayKey(new Date());
      const end = dayKey(new Date(Date.now() + 7 * 86400000));
      for (const rule of eventRules) {
        try {
          const data = await api('/api/portfolio/events', {symbol:rule.symbol, exchange:rule.exchange});
          if (!state.rules.some(item => item.id === rule.id)) continue;
          rule.lastCheck = Date.now();
          for (const event of data.events) {
            const id = `${event.date}/${event.name}`;
            if (event.upcoming && event.date >= today && event.date <= end && !rule.seen.includes(id)) {
              addAlert(`${rule.exchange}:${rule.symbol} · ${event.name}`,
                `Effective ${event.date} · ${data.source} · Checked ${showTime(data.checked_at)} IST`);
              rule.seen.push(id);
            }
          }
          rule.seen = rule.seen.slice(-100);
        } catch (error) { if (!warnings.includes(error.message)) warnings.push(error.message); }
      }
      save();
      renderAlerts();
      $('alert-status').textContent = warnings.length ? warnings.join(' ') : `Last checked ${showTime(Date.now())} IST.`;
    } finally {
      checkingAlerts = false;
      button.disabled = false;
    }
  }

  $('check-alerts').addEventListener('click', () => {
    if (!state.rules.length || isPagesPreview) {
      $('alert-status').textContent = isPagesPreview ? 'Open the live dashboard to check alerts.' : 'Add an alert first.';
      return;
    }
    checkAlerts(true);
  });
  if (!isPagesPreview) {
    window.setInterval(checkAlerts, 60000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) checkAlerts(); });
  }

  const journalStrategy = $('journal-strategy');
  for (const [value, name] of Object.entries(strategyNames)) journalStrategy.add(new Option(name, value));
  journalStrategy.value = researchDefaults.strategy;
  const journalNet = entry => (entry.exit - entry.entry) * entry.qty - entry.costs;

  function renderJournal() {
    const strategy = journalStrategy.value;
    const trades = state.journal.filter(entry => entry.strategy === strategy);
    const net = trades.reduce((total, entry) => total + journalNet(entry), 0);
    const winRate = trades.length ? trades.filter(entry => journalNet(entry) > 0).length / trades.length * 100 : null;
    const reference = state.backtests[strategy];
    const stats = reference?.validation.out_of_sample;
    const sameSymbol = reference ? trades.filter(entry => entry.symbol === reference.symbol && entry.exchange === reference.exchange) : [];
    const comparableWinRate = sameSymbol.length ? sameSymbol.filter(entry => journalNet(entry) > 0).length * 100 / sameSymbol.length : null;
    $('journal-summary').innerHTML = `<h3>${escapeHtml(strategyNames[strategy])}</h3><div class="rows">${[
      pair('Journal trades', trades.length), pair('Actual net P&L', trades.length ? rupees(net) : null),
      pair('Actual win rate', winRate == null ? null : fmt(winRate) + '%'),
      pair('Actual win rate for backtest symbol', comparableWinRate == null ? null : fmt(comparableWinRate) + '%'),
      pair('Actual trades for backtest symbol', reference ? sameSymbol.length : null),
      pair('Holdout win rate', reference?.validation.verified && stats?.win_rate != null ? fmt(stats.win_rate) + '%' : 'Not verified'),
      pair('Holdout trades', stats?.trades)
    ].join('')}</div><p class="hint">${reference
      ? `Latest holdout: ${escapeHtml(reference.exchange + ':' + reference.symbol)} · Started ${escapeHtml(reference.validation.holdout_start)}. Journal and holdout conditions and periods can differ.`
      : 'Run a backtest for this strategy to see a comparison.'}</p>`;
    $('journal-list').replaceChildren(...trades.slice().reverse().map(entry => item(`${entry.exchange}:${entry.symbol} · ${entry.date} · ${rupees(journalNet(entry))} net`,
      `${entry.qty} shares · Entry ${rupees(entry.entry)} · Stop ${rupees(entry.stop)} · Exit ${rupees(entry.exit)} · Costs ${rupees(entry.costs)} · ${entry.reason}`,
      action('Remove', () => remove('journal', entry.id, renderJournal)))));
  }

  $('journal-form').addEventListener('submit', event => {
    event.preventDefault();
    const symbol = normalize($('journal-symbol').value);
    const reason = $('journal-reason').value.trim();
    if (!validSymbol(symbol) || !reason) { $('portfolio-message').textContent = 'Enter a valid symbol and an entry reason.'; return; }
    const values = Object.fromEntries(['qty','entry','stop','exit','costs'].map(name => [name, $('journal-' + name).valueAsNumber]));
    state.journal.push({id:uid(), symbol, exchange:$('journal-exchange').value, reason, strategy:journalStrategy.value, date:$('journal-date').value, ...values});
    for (const field of ['symbol','date','qty','entry','stop','exit','reason']) $('journal-' + field).value = '';
    $('journal-costs').value = '0';
    save();
    renderJournal();
  });
  journalStrategy.addEventListener('change', renderJournal);
  document.addEventListener('swingtrade:backtest', ({detail}) => {
    state.backtests[detail.strategy] = detail;
    save();
    renderJournal();
  });

  $('watchlist-results').addEventListener('click', event => {
    const button = event.target.closest('.scan-evidence');
    if (!button) return;
    const form = $('evidence-form');
    form.closest('details').open = true;
    $('evidence-symbol').value = button.dataset.symbol;
    $('evidence-exchange').value = button.dataset.exchange;
    $('evidence-symbol').focus();
  });

  $('evidence-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (isPagesPreview || !requireScannerConnection()) return;
    const status = $('evidence-status');
    const symbol = normalize($('evidence-symbol').value);
    const sector = $('evidence-sector').value.trim();
    if (!validSymbol(symbol) || (sector && !/^Nifty [A-Za-z0-9 &-]+$/.test(sector))) {
      status.textContent = 'Enter a valid stock symbol and, optionally, a Nifty sector index.';
      return;
    }
    const button = event.target.querySelector('button');
    button.disabled = true;
    status.textContent = 'Checking broker evidence…';
    $('evidence-results').replaceChildren();
    try {
      const data = await api('/api/scan/evidence', {symbol, exchange:$('evidence-exchange').value, sector_index:sector || null});
      const {relative, sector:trend, events} = data;
      const eventItems = events?.events.map(entry => item(entry.name, `${entry.date} · ${entry.upcoming ? 'Upcoming' : 'Past'}`)) ?? [];
      $('evidence-results').innerHTML = `<div class="rows">${[
        pair('Stock return', relative ? fmt(relative.stock) + '%' : 'Not verified'),
        pair('Nifty 50 return', relative ? fmt(relative.benchmark) + '%' : 'Not verified'),
        pair('Relative performance', relative ? fmt(relative.difference) + ' percentage points' : 'Not verified'),
        pair('20-session comparison date', relative?.as_of),
        pair('Sector direction', trend ? `${trend.index} · ${trend.direction} · ${trend.as_of}` : 'Not verified'),
        pair('Corporate actions', events ? `${events.events.length} reported · Checked ${showTime(events.checked_at)} IST` : 'Not verified')
      ].join('')}</div>`;
      if (eventItems.length) {
        const list = document.createElement('ul');
        list.className = 'portfolio-list';
        list.append(...eventItems);
        $('evidence-results').append(list);
      }
      status.textContent = `Source: ${data.source}. This evidence does not qualify a trade by itself.`;
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  });

  document.addEventListener('swingtrade:provider-change', () => {
    quotes.clear();
    for (const rule of state.rules) {
      if (rule.type === 'event') continue;
      rule.previous = null;
      rule.lastTime = null;
    }
    save();
    renderHoldings();
    $('portfolio-status').textContent = '';
  });
  renderLists();
  renderHoldings();
  renderAlerts();
  renderJournal();
})();
