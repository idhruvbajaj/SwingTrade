(() => {
  const $ = id => document.getElementById(id);
  const names = {
    early_reversal:'Early Bullish Reversal', confirmed_reversal:'Confirmed Bullish Reversal',
    ema_pullback:'EMA 9/20 Trend Pullback', ema_reversal:'EMA 20/50 Trend Reversal',
    divergence:'RSI and MACD Bullish Divergence', volume_breakout:'Volume Breakout',
    high_win_pullback:'High Win-Rate Trend Pullback', combined_fundamental:'AI Combined Technical and Fundamental Strategy'
  };
  const money = value => value == null ? 'Not verified' : `₹${fmt(value)}`;
  const rate = value => value == null ? 'Not verified' : `${fmt(value)}%`;
  const value = data => escapeHtml(data == null ? 'Not verified' : fmt(data));
  const grid = fields => `<div class="rows">${fields.map(([label,data]) => pair(escapeHtml(label),data)).join('')}</div>`;
  const dateTime = raw => {
    if (!raw) return 'Time not verified';
    const date = new Date(/^\d+$/.test(String(raw)) ? Number(raw) : raw);
    return Number.isFinite(date.getTime()) ? date.toLocaleString('en-IN',{timeZone:'Asia/Kolkata'}) + ' IST' : String(raw);
  };
  const clear = element => element.replaceChildren();
  const sectorButton = $('sector-refresh');
  const sectorStatus = $('sector-status');
  const sectorResults = $('sector-results');
  sectorButton.addEventListener('click', async () => {
    const provider = providerPicker.value;
    sectorResults.replaceChildren();
    sectorStatus.textContent = 'Loading completed NSE sessions…';
    sectorButton.disabled = true;
    try {
      const data = await api('/api/scan/sectors', {});
      if (provider !== providerPicker.value) {
        sectorStatus.textContent = 'Broker changed. Load the dashboard again.';
        return;
      }
      const market = data.market;
      const averages = Object.values(market.ema);
      const trend = averages.every(ema => market.close > ema) ? 'Bullish' :
        averages.every(ema => market.close < ema) ? 'Bearish' : 'Mixed';
      sectorStatus.textContent = `Nifty 50 ${trend.toLowerCase()} · Session ${market.as_of} · ${data.source} · Checked ${dateTime(data.generated_at)}`;
      const breadth = data.breadth;
      if (breadth) sectorStatus.textContent += ` · Nifty 50 breadth (NSE): ${breadth.advancing} up, ${breadth.declining} down, ${breadth.unchanged} flat`;
      else sectorStatus.textContent += ' · Breadth not verified';
      const fields = [
        ['Sector', row => row.sector],
        ['Index', row => row.index],
        ['1 week', row => row.returns?.[5], rate],
        ['1 month', row => row.returns?.[21], rate],
        ['3 months', row => row.returns?.[63], rate],
        ['1-month excess (pp)', row => row.relative_21_pp],
        ['Above EMAs', row => Object.keys(row.ema ?? {}).filter(period => row.close > row.ema[period]).join(', '), v => v || 'None'],
        ['Index score /100', row => row.index_score]
      ];
      const ranked = data.sectors.filter(row => row.index_score != null);
      const top = ranked.filter(row => row.index_score >= 70).slice(0, 3).map(row => row.sector);
      const weak = ranked.filter(row => row.index_score <= 30).slice(-3).reverse().map(row => row.sector);
      const tiles = ranked.map(row => `<button type="button" data-sector="${value(row.sector)}"
        class="${top.includes(row.sector) ? 'leader' : weak.includes(row.sector) ? 'laggard' : ''}"
        ${row.screenable ? '' : 'disabled'}>${value(row.sector)}<br>${value(rate(row.returns[21]))} · ${value(row.index_score)}/100</button>`).join('');
      sectorResults.innerHTML = `<div class="heatmap" aria-label="Sector heatmap">${tiles}</div><p>Top bullish sectors: ${value(top.join(', ') || 'None verified')}</p>
        <p>Weakest sectors: ${value(weak.join(', ') || 'None verified')}</p>
        <div class="scroll" role="region" aria-label="NSE sector index rankings" tabindex="0">
        <table><thead><tr>${fields.map(([label], index) => `<th scope="col"><button type="button" data-sector-sort="${index}">${value(label)}</button></th>`).join('')}</tr></thead><tbody></tbody></table></div>`;
      let sortIndex = 7;
      let direction = -1;
      const render = () => {
        const getter = fields[sortIndex][1];
        const rows = [...data.sectors].sort((a, b) => {
          const left = getter(a), right = getter(b);
          if (left == null) return right == null ? 0 : 1;
          if (right == null) return -1;
          return direction * (typeof left === 'number' ? left - right : String(left).localeCompare(right));
        });
        sectorResults.querySelector('tbody').innerHTML = rows.map(row => `<tr>${fields.map(([, getter, formatter], index) => {
          const data = getter(row);
          const text = data == null ? (index === 7 ? row.issue : null) : (formatter ? formatter(data) : data);
          const direction = index >= 2 && index <= 5 && data != null ?
            (data > 0 ? 'up' : data < 0 ? 'down' : '') : '';
          return index === 0 ? `<th scope="row">${value(text)}</th>` :
            `<td data-direction="${direction}">${value(text)}</td>`;
        }).join('')}</tr>`).join('');
        sectorResults.querySelectorAll('thead th').forEach((th, index) => {
          if (sortIndex === index) th.setAttribute('aria-sort', direction === 1 ? 'ascending' : 'descending');
          else th.removeAttribute('aria-sort');
        });
      };
      sectorResults.querySelectorAll('[data-sector-sort]').forEach((button, index) => button.addEventListener('click', () => {
        direction = sortIndex === index ? -direction : (index < 2 ? 1 : -1);
        sortIndex = index;
        render();
      }));
      render();
      document.dispatchEvent(new CustomEvent('swingtrade:market-loaded', {detail:data}));
    } catch (error) {
      sectorStatus.textContent = error.message;
    } finally {
      sectorButton.disabled = false;
    }
  });
  let scanRun, backtestRun, detailRun;
  const autoSessions = new Set();
  const scans = $('reversal-results');
  const status = $('reversal-status');
  const details = $('advanced-scan-detail');
  const limit = 10;
  let rejectedReports = [];
  let researchSettings = {};

  function shortlist(candidates) {
    return [...candidates].sort((a,b) => (b.score?.total ?? 0) - (a.score?.total ?? 0) ||
      (b.score?.technical ?? 0) - (a.score?.technical ?? 0) || a.symbol.localeCompare(b.symbol) || a.exchange.localeCompare(b.exchange)).slice(0,limit);
  }

  const failed = 'VERIFICATION FAILED – Data retrieval or AI processing error.';
  const checkLabel = check => !check ? 'Unavailable' :
    check.issues.some(issue => issue.kind === 'error') ? 'Failed' :
    check.issues.some(issue => issue.kind === 'stale') ? 'Outdated' :
    check.issues.length ? 'Incomplete' : 'Completed';

  function verificationIssues(report) {
    return [...Object.values(report?.checks ?? {}).flatMap(check => check.issues),
      ...(report?.quote_issues ?? [])];
  }

  function renderScan() {
    const examinationOpen = scans.querySelector('.scan-rejected')?.open;
    const headings = ['Rank','Stock','LTP','Change %','Technical /35','Fundamental /30','Reversal stage',
      'AI decision','Entry','Stop-loss','Target 1','Reward/risk','Verification'].map(label=>`<th scope="col">${label}</th>`).join('');
    const button = (item, index, rejected=false) => `<button type="button" class="advanced-candidate"
      data-rank="${index}" data-list="${rejected ? 'rejected' : 'qualified'}">${value(item.exchange)}:${value(item.symbol)}</button>`;
    scans.innerHTML = ['EARLY-STAGE BULLISH OPPORTUNITIES','CONFIRMED BULLISH REVERSALS'].map((title,index)=>{
      const rows = advancedShortlist.map((item,rank)=>({item,rank})).filter(({item})=>
        (item.detail.recommendation.stage === 'CONFIRMED') === Boolean(index)).map(({item,rank})=>{
        const {quote,recommendation,qualification}=item.detail;
        const plan = recommendation.plan;
        return `<tr><td>${rank+1}</td><th scope="row">${button(item,rank)}</th>
          <td>${value(money(quote.ltp))}</td><td>${value(rate(quote.change_pct))}</td>
          <td>${value(item.score.technical)}</td><td>${value(item.score.fundamental)}</td>
          <td>${value(recommendation.stage)}</td><td>${value(recommendation.decision)}</td>
          <td>${plan ? value(plan.entry_low === plan.entry_high ? money(plan.entry_low) : `${money(plan.entry_low)}–${money(plan.entry_high)}`) : '—'}</td>
          <td>${plan ? value(money(plan.stop)) : '—'}</td><td>${plan ? value(money(plan.target1)) : '—'}</td>
          <td>${plan ? value(plan.reward_risk) + ':1' : '—'}</td><td>${value(qualification)}</td></tr>`;
      }).join('');
      return `<h3>${title}</h3>${rows ? `<div class="scroll" tabindex="0" role="region" aria-label="${title}">
        <table class="scan-table"><thead><tr>${headings}</tr></thead><tbody>${rows}</tbody></table></div>` : '<p class="hint">No qualifying stocks in this stage.</p>'}`;
    }).join('');
    if (!advancedShortlist.length && (!scanProgress || scanProgress.complete)) {
      scans.insertAdjacentHTML('afterbegin','<p><strong>NO QUALIFYING STOCKS</strong></p>');
    }
    if (rejectedReports.length) {
      scans.insertAdjacentHTML('beforeend',`<details class="portfolio-box scan-rejected" ${examinationOpen ? 'open' : ''}>
        <summary>Recent candidates that did not qualify</summary><ul>${rejectedReports.map((item,i)=>{
          const problem = verificationIssues(item.detail).find(issue=>issue.kind==='error');
          const reason = item.detailError ?? (problem ? `${problem.source} · ${problem.error}` : item.detail?.recommendation.reason);
          return `<li class="scan-report-source">${button(item,i,true)} · ${value(item.detail?.recommendation.decision ?? 'NO TRADE')}
            · ${value(item.detail?.qualification ?? failed)}<p class="hint">${value(reason)}</p></li>`;
        }).join('')}</ul></details>`);
    }
  }

  let scanProgress;
  const scanFields = ['scan-market','scan-turnover','scan-min-price','scan-min-candles','scan-capital','scan-risk','scan-cost'].map($);
  async function startScan() {
    if (isPagesPreview || scanRun || !requireScannerConnection()) return;
    const invalid = scanFields.find(field => !field.checkValidity() || !field.value);
    if (invalid) {
      invalid.closest('details').open = true;
      invalid.reportValidity();
      return;
    }
    const params = {market:scanFields[0].value,min_turnover:scanFields[1].valueAsNumber,
      min_price:scanFields[2].valueAsNumber,min_candles:scanFields[3].valueAsNumber};
    researchSettings = {min_turnover:params.min_turnover,min_price:params.min_price,
      capital:scanFields[4].valueAsNumber,risk_percent:scanFields[5].valueAsNumber,cost_bps:scanFields[6].valueAsNumber};
    const control = new AbortController();
    scanRun = control;
    detailRun?.abort();
    const snapshot = indiaScanTime();
    const identity = JSON.stringify([providerPicker.value, params, researchSettings, snapshot.day, snapshot.hour >= 18]);
    if (!scanProgress || scanProgress.identity !== identity) {
      scanProgress = {identity, offset:0, checked:0, unavailable:0, total:0,
        matched:0, reviewed:0, queue:[], complete:false};
      advancedShortlist = [];
      rejectedReports = [];
      clear(scans);
      clear(details);
      $('scanner-setup-issues').hidden = true;
    }
    const progress = scanProgress;
    const active = new Set();
    $('reversal-start').disabled = true;
    $('reversal-stop').hidden = false;
    for (const field of scanFields) field.disabled = true;
    status.textContent = progress.checked ? 'Resuming scan…' : 'Loading equity universe…';

    function showProgress() {
      if (control.signal.aborted) return;
      status.textContent = `${progress.checked}/${progress.total} checked · ${progress.matched} technical matches · ${progress.reviewed} reports processed · ${progress.unavailable} unavailable`;
    }
    function reviewNext() {
      while (!control.signal.aborted && active.size < 2 && progress.queue.length) {
        const item = progress.queue.shift();
        const work = (async () => {
          try {
            item.detail = await api('/api/scan/advanced/detail', {symbol:item.symbol,exchange:item.exchange,...researchSettings}, control.signal);
            control.signal.throwIfAborted();
            item.score = item.detail.scores;
          } catch (error) {
            if (control.signal.aborted) {
              progress.queue.unshift(item);
              return;
            }
            item.detailError = error.message;
          }
          progress.reviewed++;
          if (!control.signal.aborted) {
            if (item.detail?.recommendation.qualified) advancedShortlist = shortlist([...advancedShortlist,item]);
            else rejectedReports = [item,...rejectedReports].slice(0,limit);
            renderScan();
            showProgress();
          }
        })();
        active.add(work);
        work.finally(() => {
          active.delete(work);
          reviewNext();
        });
      }
    }

    try {
      reviewNext();
      while (progress.offset !== null && !control.signal.aborted) {
        const batch = await api('/api/scan/advanced',{...params,offset:progress.offset},control.signal);
        if (control.signal.aborted) break;
        if (Array.isArray(batch.setup_issues) && JSON.stringify(batch.setup_issues) !== progress.setup) {
          progress.setup = JSON.stringify(batch.setup_issues);
          const setup = $('scanner-setup-issues');
          setup.hidden = batch.setup_issues.length === 0;
          setup.innerHTML = batch.setup_issues.length ? `<details class="portfolio-box"><summary>Verification setup needs attention</summary>
            <ul>${batch.setup_issues.map(issue => `<li>${value(issue)}</li>`).join('')}</ul></details>` : '';
        }
        progress.checked += batch.checked;
        progress.unavailable += batch.unavailable;
        progress.total = batch.total;
        progress.matched += batch.results.length;
        progress.offset = batch.next_offset;
        progress.queue.push(...batch.results);
        showProgress();
        reviewNext();
      }
      while (active.size && !control.signal.aborted) await Promise.race(active);
      if (!control.signal.aborted) {
        progress.complete = true;
        scanProgress = undefined;
        renderScan();
        status.textContent += ` · Last scan ${dateTime(new Date().toISOString())}`;
      }
    } catch (error) {
      if (!control.signal.aborted) {
        showProgress();
        control.abort();
        status.textContent += ` · ${error.message}`;
      }
    } finally {
      if (scanRun === control) {
        await Promise.allSettled(active);
        scanRun = undefined;
        $('reversal-start').textContent = progress.complete ? 'REFRESH SCAN' : scanProgress === progress ? 'Resume scan' : 'START SCAN';
        $('reversal-start').disabled = false;
        $('reversal-stop').hidden = true;
        for (const field of scanFields) field.disabled = false;
      }
    }
  }

  function indiaScanTime() {
    const india = new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',hourCycle:'h23'}).formatToParts(new Date());
    const parts = Object.fromEntries(india.map(part => [part.type,part.value]));
    return {day:`${parts.year}-${parts.month}-${parts.day}`, hour:Number(parts.hour)};
  }

  function scheduleScan() {
    if (isPagesPreview || !scannerBrokerConnected()) return;
    const {day,hour} = indiaScanTime();
    const weekday = new Date(day + 'T12:00:00Z').getUTCDay();
    const key = `${providerPicker.value}:${day}`;
    if (weekday >= 1 && weekday <= 5 && hour >= 18 && !autoSessions.has(key) && !scanRun) {
      autoSessions.add(key);
      startScan();
    }
  }

  $('reversal-start').addEventListener('click', startScan);
  $('reversal-stop').addEventListener('click', () => {
    scanRun?.abort();
    status.textContent += ' · Stopped. Results are partial.';
  });
  document.addEventListener('swingtrade:scanner-open', () => { if ($('reversal-start').closest('details').open) scheduleScan(); });
  if (!isPagesPreview) setInterval(() => {
    if ($('reversal-start').closest('details').open && document.visibilityState === 'visible' && $('tab-scanner').getAttribute('aria-selected') === 'true') scheduleScan();
  }, 60000);

  scans.addEventListener('click', async event => {
    const button = event.target.closest('.advanced-candidate');
    if (!button || !requireScannerConnection()) return;
    const reports = button.dataset.list === 'rejected' ? rejectedReports : advancedShortlist;
    const item = reports[Number(button.dataset.rank)];
    if (!item) return;
    detailRun?.abort();
    const control = new AbortController();
    detailRun = control;
    details.textContent = 'Retrieving verification report…';
    try {
      const report = item.detail ?? await api('/api/scan/advanced/detail',{symbol:item.symbol,exchange:item.exchange,...researchSettings},control.signal);
      if (control.signal.aborted) return;
      item.detail = report;
      item.score = report.scores;
      const {technical,fundamental,news,ai} = report.checks;
      const articles = news.evidence.articles ?? [];
      const issues = [...verificationIssues(report), ...(report.market?.issues ?? [])];
      const textValue = val => val && typeof val === 'object' ? JSON.stringify(val) : val;
      const fields = data => Object.entries(data ?? {}).filter(([key])=> !['relative_closes','prior_highs'].includes(key)
        && !key.endsWith('_url') && key !== 'url').map(([key,val])=>[key,textValue(val)]);
      const rec = report.recommendation;
      const bulletList = entries => `<ul>${entries.map(entry => `<li>${value(entry)}</li>`).join('')}</ul>`;
      details.innerHTML = `<section class="panel"><h3>${value(item.company)} · ${value(report.exchange)}:${value(report.symbol)}</h3>
        <p role="status">${value(report.qualification)}</p>${grid([
          ['Technical',checkLabel(technical)], ['Fundamental',checkLabel(fundamental)],
          ['News',checkLabel(news)], ['AI review',checkLabel(ai)],
          ['Latest price',money(report.quote?.ltp)], ['Price timestamp',/^\d{4}-\d{2}-\d{2}$/.test(report.quote?.last_trade_time ?? '') ? report.quote.last_trade_time : dateTime(report.quote?.last_trade_time)],
          ['Quote source',report.quote?.source], ['Technical source',technical.source],
          ['Fundamental source',fundamental.source], ['Latest quarterly period',fundamental.evidence.quarterly?.period],
          ['Latest annual period',fundamental.evidence.annual?.period], ['Latest news source',articles[0]?.source],
          ['Latest publication date',articles[0]?.publication_date], ['AI verification time',dateTime(ai.evidence.timestamp)]
        ])}
        <h3>Recommendation and trade plan</h3>
        ${grid([['AI assessment',ai.evidence.decision],['Final decision',rec.decision],['Stage',rec.stage],['Risk gate result',rec.reason],
          ['Price type',report.quote.price_kind],['Business assessment',ai.evidence.business_health],['Thesis',ai.evidence.thesis],
          ...fields(rec.plan)])}
        <h3>Ranking breakdown</h3>${grid([
          ['Technical /35',report.scores?.technical], ['Fundamental /30',report.scores?.fundamental],
          ['Volume /15',report.scores?.volume], ['News /10',report.scores?.news],
          ['Market and sector /10',report.scores?.market_sector], ['Total /100',report.scores?.total]
        ])}
        <h3>Institutional evidence scorecard</h3><p class="hint">Momentum awards 10 points per positive 20-session relative return against the Nifty 50 and sector. Incomplete components leave the overall score unverified.</p>
        ${grid([
          ['Fundamentals /100',report.evidence_scorecard?.fundamental_100],['Fundamental strength /25',report.evidence_scorecard?.fundamental_25],
          ['Technical strength /25',report.evidence_scorecard?.technical_25],['Momentum and relative strength /20',report.evidence_scorecard?.momentum_20],
          ['Volume and institutional activity /10',report.evidence_scorecard?.volume_institutional_10],
          ['Peer valuation /10',report.evidence_scorecard?.valuation_10],['Risk and liquidity /10',report.evidence_scorecard?.risk_liquidity_10],
          ['Overall /100',report.evidence_scorecard?.overall_100],['NSE delivery percentage',rate(report.exchange_delivery?.percentage)],
          ['NSE delivery volume, last five vs prior five',rate(report.exchange_delivery?.five_session_growth)],
          ['NSE delivery date',report.exchange_delivery?.date]
        ])}
        <h3>Completed candles</h3>
        ${Object.entries(technical.evidence).map(([label,data])=>`<h4>${value(label)}</h4>${grid(fields(data))}${data.pivot_dates?.length ? grid([['Swing low dates',data.pivot_dates.join(', ')]]) : ''}`).join('')}
        <h3>Company figures</h3>
        ${Object.entries(fundamental.evidence).map(([label,data])=>`<h4>${value(label)}</h4>${grid(fields(data))}
          ${Object.entries(data).filter(([key]) => key.endsWith('_url') || key === 'url')
            .map(([key,url]) => `<p>${value(key === 'url' ? 'Filing' : key.replace('_url',''))} ${newsSource(url)}</p>`).join('')}`).join('')}
        <h3>News and disclosures</h3>
        <p>${value(news.evidence.from)} to ${value(news.evidence.to)} · Completed sources ${value(news.evidence.checked_channels?.join(', ') || 'Unavailable')}</p>
        <ul>${articles.map(article => `<li><strong>${value(article.title)}</strong> · ${value(article.source)} · Published ${value(article.publication_date)} · Event ${value(article.event_date ?? 'Date unavailable')} · ${value(article.classification)} ${newsSource(article.url)}<p>${value(article.summary)}</p></li>`).join('')}</ul>
        <h3>Material events and likely effect</h3>
        <ul>${(ai.evidence.event_assessments ?? []).map(event=>`<li>${value(event.title)} · ${value(event.publication_date)}
          · ${event.confirmed ? 'Official disclosure' : 'Unconfirmed'} · ${value(event.impact)} · ${value(event.reason)} ${newsSource(event.url)}</li>`).join('')}</ul>
        <h3>AI analysis</h3>
        ${grid([['Model',ai.evidence.model], ...['technical','fundamental','news'].flatMap(key => [[key, ai.evidence[key]?.reason],
          [`${key} evidence IDs`, ai.evidence[key]?.evidence_ids.join(', ')]])])}
        ${grid(Object.entries(ai.evidence.answers ?? {}).map(([key,answer])=>[key.replaceAll('_',' '),`${answer.reason} (${answer.evidence_ids.join(', ')})`]))}
        ${ai.evidence.risks?.length ? '<h4>Risks</h4>' + bulletList(ai.evidence.risks) : ''}
        ${ai.evidence.missing_information?.length ? '<h4>Missing information flagged by AI</h4>' + bulletList(ai.evidence.missing_information) : ''}
        <h3>Market and sector evidence</h3>${grid(fields(report.market).filter(([key])=>key !== 'issues'))}
        <h3>Source errors and missing fields</h3>
        ${issues.length ? bulletList(issues.map(issue => `${issue.field} · ${issue.source} · ${issue.error}`)) : '<p>All required checks completed.</p>'}
        <button type="button" id="candidate-backtest">Backtest this signal</button></section>`;
      $('candidate-backtest').addEventListener('click',()=>openReversalBacktest(item.symbol,item.exchange,
        rec.stage==='CONFIRMED'?'confirmed_reversal':'early_reversal'));
      details.focus();
    } catch (error) {
      if (!control.signal.aborted) details.textContent = `${failed} ${error.message}`;
    }
  });

  const strategy = $('backtest-strategy');
  for (const [id,name] of Object.entries(names)) strategy.add(new Option(name,id));
  const universe = $('bt-universe');
  const savedWatchlists = $('bt-saved-watchlist');
  function populateWatchlists() {
    savedWatchlists.replaceChildren(new Option('Choose a saved list',''));
    try {
      const lists = JSON.parse(localStorage.getItem('swingtrade.portfolio.v1'))?.lists ?? [];
      for (const entry of lists) if (typeof entry.name === 'string' && Array.isArray(entry.symbols)) {
        savedWatchlists.add(new Option(entry.name,entry.symbols.join(', ')));
      }
    } catch {}
  }
  savedWatchlists.addEventListener('change',()=>{
    if (savedWatchlists.value) $('bt-watchlist').value=savedWatchlists.value;
  });
  function setUniverse() {
    const single = universe.value === 'single', watch = universe.value === 'watchlist';
    $('bt-symbol-field').hidden = $('bt-exchange-field').hidden = !single;
    $('bsymbol').required = single;
    $('bt-watchlist-field').hidden = !watch;
    $('bt-watchlist').required = watch;
    if (watch) populateWatchlists();
    $('bt-market-field').hidden = universe.value !== 'all';
  }
  universe.addEventListener('change',setUniverse);
  setUniverse();
  const btForm = $('advanced-backtest-form'), output = $('btresult'), btStatus = $('bterr');
  let csvRows = [], csvMetrics = [];

  function listingInput() {
    if (universe.value === 'scanner') return advancedShortlist.map(({exchange,symbol})=>({exchange,symbol}));
    if (universe.value === 'single') return [{exchange:$('bexchange').value,symbol:$('bsymbol').value.trim().toUpperCase()}];
    if (universe.value !== 'watchlist') return [];
    const entries = [...new Set($('bt-watchlist').value.trim().toUpperCase().split(/[\s,]+/).filter(Boolean))];
    return entries.map(text => {
      const [exchange,symbol] = text.includes(':') ? text.split(':') : ['NSE',text];
      return {exchange,symbol};
    });
  }

  const splitNames = {development:'Development · 60%',validation:'Validation · 20%',out_of_sample:'Out of sample · 20%'};
  function splitGrid(stats, gross) {
    return grid([['Trades',stats.trades],['Wins',stats.winning_trades],['Losses',stats.losing_trades],['Win rate',rate(stats.win_rate)],
      ['Gross profit',money(stats.gross_profit)],[gross?'P&L before costs':'Net profit',money(stats.net_profit)],
      ['Total return',rate(stats.return_pct)],['CAGR',rate(stats.cagr)],['Sharpe (zero risk-free rate)',stats.sharpe],['Sortino (zero threshold)',stats.sortino],['Profit factor',stats.profit_factor],
      ['Expectancy',money(stats.expectancy)],['Max drawdown',rate(stats.max_drawdown_pct)],['Average win',money(stats.average_win)],
      ['Average loss',money(stats.average_loss)],['Avg holding (sessions)',stats.average_holding],['Win streak',stats.max_win_streak],
      ['Loss streak',stats.max_loss_streak],['Nifty 50 return',rate(stats.benchmark_return)],['Open positions at split end',stats.open_positions]]);
  }

  function drawChart(canvas, points, metric) {
    if (!points?.length || !canvas.getContext) return;
    const bounds = canvas.getBoundingClientRect();
    if (!bounds.width) return;
    const dpr = window.devicePixelRatio || 1;
    const width = bounds.width, height = bounds.height;
    canvas.width = width*dpr; canvas.height = height*dpr;
    const ctx = canvas.getContext('2d');
    ctx.scale(dpr,dpr);
    const data = points.map(row=>row[metric]);
    const low = Math.min(...data), high = Math.max(...data);
    ctx.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
    ctx.lineWidth = 2;
    ctx.beginPath();
    data.forEach((v,i) => {
      const x = 4 + (width-8)*i / Math.max(1,data.length-1);
      const y = 4 + (height-8)*(high===low?.5:(high-v)/(high-low));
      if (i===0) ctx.moveTo(x,y); else ctx.lineTo(x,y);
    });
    ctx.stroke();
  }

  function renderSingle(report, params) {
    const result = report.strategies ?? [];
    if (!result.length) { output.textContent = report.error ?? 'No results returned.'; return; }
    const qualifying = result.filter(row=>row.viable);
    const holdout = row => row.splits.out_of_sample;
    const leading = (sort) => qualifying.slice().sort(sort)[0]?.name ?? 'No validated strategy';
    output.innerHTML = `<h3>${value(report.exchange)}:${value(report.symbol)}</h3>${grid([
      ['Best risk-adjusted holdout',leading((a,b)=>b.score-a.score)],
      ['Highest validated win rate',leading((a,b)=>holdout(b).win_rate-holdout(a).win_rate)],
      ['Lowest validated drawdown',leading((a,b)=>holdout(a).max_drawdown_pct-holdout(b).max_drawdown_pct)],
      ['Best validated profit factor',leading((a,b)=>factor(holdout(b).profit_factor)-factor(holdout(a).profit_factor))],
      ['Candidate for paper trading',leading((a,b)=>b.score-a.score)]
    ])}`;
    for (const row of result) {
      const wrapper = document.createElement('details');
      wrapper.className = 'portfolio-box';
      wrapper.open = result.length === 1;
      wrapper.innerHTML = `<summary>${value(row.name)} · ${value(row.decision)}</summary>` +
        (row.reason ? `<p>${value(row.reason)}</p>` : Object.entries(row.splits).map(([key,stats])=>
          `<h3>${splitNames[key]}</h3>${splitGrid(stats,params.cost_bps==null)}`).join(''));
      if (row.splits) {
        for (const [split, stats] of Object.entries(row.splits)) {
          csvMetrics.push([report.exchange,report.symbol,row.name,split,row.decision,stats.trades,stats.win_rate,
            stats.net_profit,stats.return_pct,stats.max_drawdown_pct,stats.profit_factor,stats.benchmark_return]);
        }
        const stats = holdout(row);
        const timeSeries = document.createElement('div');
        timeSeries.innerHTML = `<h3>Holdout equity</h3><canvas class="advanced-chart" role="img" aria-label="Holdout equity curve"></canvas>
          <h3>Holdout drawdown</h3><canvas class="advanced-chart" role="img" aria-label="Holdout drawdown curve"></canvas>
          <h3>Monthly P&L</h3>${grid(Object.entries(stats.monthly).map(([period,num])=>[period,money(num)]))}
          <h3>Annual realised returns</h3>${grid(Object.entries(stats.annual).map(([period,num])=>[period,rate(num)]))}
          <h3>Fixed-rule walk-forward windows</h3>${grid((row.walk_forward ?? []).map(fold=>[String(fold.year),`${fold.trades} trades · ${rate(fold.return_pct)} return · ${rate(fold.drawdown)} drawdown`]))}
          <h3>Holdout market regimes</h3>${grid(Object.entries(stats.regimes ?? {}).map(([regime,data])=>[regime,`${data.trades} trades · ${rate(100*data.wins/data.trades)} win rate · ${money(data.net)} P&L`]))}`;
        wrapper.append(timeSeries);
        const charts = timeSeries.querySelectorAll('canvas');
        const paint = () => { if (wrapper.open) { drawChart(charts[0],stats.curve,'equity'); drawChart(charts[1],stats.curve,'drawdown'); } };
        wrapper.addEventListener('toggle',paint);
        const rows = Object.entries(row.splits).flatMap(([split,data])=>data.history.map(trade => {
          csvRows.push([report.exchange,report.symbol,row.name,split,trade.entry_date,trade.exit_date,trade.qty,trade.entry,trade.exit,trade.stop,trade.target,trade.reason,trade.gross,trade.costs,trade.net]);
          return `<tr><td>${value(splitNames[split])}</td><td>${value(trade.entry_date)}</td><td>${value(trade.exit_date)}</td>
          <td>${value(trade.qty)}</td><td>${value(money(trade.entry))}</td><td>${value(money(trade.exit))}</td><td>${value(money(trade.stop))}</td>
          <td>${value(money(trade.target))}</td><td>${value(trade.reason)}</td><td>${value(money(trade.costs))}</td><td>${value(money(trade.net))}</td></tr>`;
        }));
        wrapper.insertAdjacentHTML('beforeend',`<h3>Trade history</h3>${rows.length ? `<div class="scroll" tabindex="0"><table><thead><tr><th>Split</th><th>Entry date</th><th>Exit date</th><th>Qty</th><th>Entry</th><th>Exit</th><th>Stop</th><th>Target</th><th>Exit reason</th><th>Costs</th><th>Net</th></tr></thead><tbody>${rows.join('')}</tbody></table></div>` : '<p>No closed trades.</p>'}`);
        output.append(wrapper);
        paint();
      } else output.append(wrapper);
    }
  }

  const factor = val => val === '∞' ? Number.MAX_VALUE : val ?? -1;
  function accumulate(summary,reports) {
    for (const report of reports) for (const row of report.strategies ?? []) {
      const existing = summary.get(row.strategy) ?? {name:row.name,symbols:0,viable:0,trades:0,scoreSum:0,winSum:0,ddSum:0};
      const stats = row.splits?.out_of_sample;
      existing.symbols++;
      if (stats) {
        existing.trades += stats.trades;
        if (row.viable) {
          existing.viable++; existing.scoreSum += row.score; existing.winSum += stats.win_rate;
          existing.ddSum += stats.max_drawdown_pct;
        }
      }
      summary.set(row.strategy,existing);
      csvRows.push([report.exchange,report.symbol,row.name,row.decision,stats?.trades,stats?.win_rate,stats?.return_pct,stats?.max_drawdown_pct,stats?.profit_factor]);
    }
  }
  function renderSummary(summary) {
    const rows = [...summary.values()].sort((a,b)=>
      (b.viable ? b.scoreSum/b.viable : -1)-(a.viable ? a.scoreSum/a.viable : -1));
    output.innerHTML = '<h3>Strategy comparison</h3><p class="hint">Statistics aggregate independent listing tests. Average win rate and drawdown include qualifying listings only.</p>' +
      (rows.length ? `<div class="scroll" tabindex="0"><table><thead><tr><th>Strategy</th><th>Listings</th><th>Qualified listings</th><th>Holdout trades</th><th>Avg win rate</th><th>Avg drawdown</th><th>Avg return/drawdown</th></tr></thead><tbody>${rows.map(row=>
        `<tr><th scope="row">${value(row.name)}</th><td>${row.symbols}</td><td>${row.viable}</td><td>${row.trades}</td>
        <td>${value(row.viable ? rate(row.winSum/row.viable) : null)}</td><td>${value(row.viable ? rate(row.ddSum/row.viable) : null)}</td><td>${value(row.viable ? row.scoreSum/row.viable : null)}</td></tr>`).join('')}</tbody></table></div>` : '<p>No validated data yet.</p>');
  }

  btForm.addEventListener('submit',async event=>{
    event.preventDefault();
    if (isPagesPreview || backtestRun) return;
    const listings = listingInput();
    if (['single','watchlist','scanner'].includes(universe.value) && (!listings.length || listings.length>100 ||
      listings.some(row=>!['NSE','BSE'].includes(row.exchange) || !/^[A-Z0-9][A-Z0-9&._-]{0,23}$/.test(row.symbol)))) {
      btStatus.textContent = universe.value === 'scanner' ? 'Run the scanner to collect a shortlist first.' : 'Enter 1–100 valid symbols.';
      return;
    }
    const params = {strategy:strategy.value,universe:universe.value,listings,market:$('bt-market').value,
      years:+$('lookback').value,timeframe:$('bt-timeframe').value,trail_atr:$('bt-trail').value ? $('bt-trail').valueAsNumber : null,capital:$('bt-capital').valueAsNumber,risk_percent:+$('bt-risk').value,
      cost_bps:$('backtest-cost').value ? $('backtest-cost').valueAsNumber : null,
      stop_percent:$('bt-stop').value ? $('bt-stop').valueAsNumber : null,atr_multiplier:$('bt-atr').valueAsNumber,
      reward_risk:$('bt-rr').valueAsNumber,holding_days:$('bt-hold').valueAsNumber,max_positions:$('bt-positions').valueAsNumber,
      max_drawdown:$('bt-drawdown').valueAsNumber};
    const control = new AbortController();
    backtestRun = control;
    clear(output);
    csvRows = []; csvMetrics = [];
    $('bt-download').hidden=true;
    $('bt-copy').hidden=true;
    $('bt-stop-run').hidden=false;
    $('btbtn').disabled=true;
    btStatus.textContent = 'Loading broker candles…';
    const summary = new Map();
    const enabledFields = [...btForm.querySelectorAll('input,select')].filter(field=>!field.disabled);
    for (const field of enabledFields) field.disabled=true;
    const single = params.universe === 'single';
    let checked=0, unavailable=0, offset=0, lastRun;
    try {
      do {
        const batch = await api('/api/backtest/advanced',{...params,offset},control.signal);
        if (control.signal.aborted) return;
        if (batch.reason) { btStatus.textContent=batch.reason; return; }
        lastRun=batch.run_at;
        checked+=batch.checked; unavailable+=batch.results.filter(item=>item.error).length;
        offset=batch.next_offset;
        if (single && batch.results[0]) {
          const report = batch.results[0];
          renderSingle(report,params);
          const priorIds = {confirmed_reversal:'bullish_reversal', high_win_pullback:'trend_pullback'};
          for (const row of report.strategies ?? []) {
            if (!priorIds[row.strategy] || !row.splits) continue;
            document.dispatchEvent(new CustomEvent('swingtrade:backtest',{detail:{
              strategy:priorIds[row.strategy],name:row.name,symbol:report.symbol,exchange:report.exchange,
              validation:{verified:row.decision!=='NOT VALIDATED',holdout_start:row.splits.out_of_sample.curve[0]?.date,
                out_of_sample:{trades:row.splits.out_of_sample.trades,win_rate:row.splits.out_of_sample.win_rate}}
            }}));
          }
        }
        if (!single) { accumulate(summary,batch.results); renderSummary(summary); }
        btStatus.textContent=`${batch.source} · ${checked}/${batch.total} checked · ${unavailable} unavailable · ${params.cost_bps==null?'Gross preview, unvalidated':'Includes entered all-in costs'}`;
        if (offset !== null) await new Promise(resolve=>setTimeout(resolve,750));
        if (control.signal.aborted) return;
      } while(offset!==null);
      btStatus.textContent += ` · Run ${dateTime(lastRun)} · ${params.timeframe} bars · Target ${params.reward_risk}R`;
      $('bt-download').hidden=!csvRows.length && !csvMetrics.length;
      $('bt-copy').hidden=$('bt-download').hidden;
      $('bt-download').dataset.single=String(single);
      $('bt-download').dataset.params=JSON.stringify(params);
      $('bt-download').dataset.run=lastRun;
    } catch(error) {
      if (!control.signal.aborted) btStatus.textContent=error.message;
    } finally {
      if (backtestRun===control) {
        backtestRun=undefined;
        $('btbtn').disabled=false;
        $('bt-stop-run').hidden=true;
        for (const field of enabledFields) field.disabled=false;
      }
    }
  });
  $('bt-stop-run').addEventListener('click',()=>{
    backtestRun?.abort();
    btStatus.textContent+=' · Stopped. Results are partial.';
  });
  function backtestCsv() {
    const button=$('bt-download');
    const headers = button.dataset.single==='true'
      ? ['Exchange','Symbol','Strategy','Period','Entry date','Exit date','Quantity','Entry','Exit','Stop','Target','Exit reason','Gross','Costs','Net']
      : ['Exchange','Symbol','Strategy','Decision','Holdout trades','Holdout win rate','Holdout return','Holdout drawdown','Holdout profit factor'];
    const summary = csvMetrics.length ? [
      ['Exchange','Symbol','Strategy','Period','Decision','Trades','Win rate','P&L','Return','Drawdown','Profit factor','Benchmark return'],
      ...csvMetrics,[]
    ] : [];
    const fields = [['Run timestamp',button.dataset.run],['Parameters',button.dataset.params],...summary,headers,...csvRows];
    const escapeCell = value => {
      const raw = String(value ?? '');
      return '"' + (typeof value === 'string' && /^[=+@-]/.test(raw) ? "'" + raw : raw).replaceAll('"','""') + '"';
    };
    return fields.map(row=>row.map(escapeCell).join(',')).join('\r\n');
  }

  $('bt-download').addEventListener('click', () => {
    const url = URL.createObjectURL(new Blob([backtestCsv()],{type:'text/csv;charset=utf-8'}));
    const link = document.createElement('a');
    link.href=url; link.download='swingtrade-backtest.csv'; link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  });

  $('bt-copy').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(backtestCsv());
      btStatus.textContent = 'Backtest CSV copied.';
    } catch {
      const field = document.createElement('textarea');
      field.setAttribute('aria-label', 'Backtest CSV');
      field.readOnly = true;
      field.value = backtestCsv();
      $('bt-copy').parentElement.after(field);
      field.select();
      btStatus.textContent = 'Select and copy the CSV text.';
    }
  });

  document.addEventListener('swingtrade:provider-change',()=>{
    scanRun?.abort(); detailRun?.abort(); backtestRun?.abort();
    scanProgress = undefined;
    $('scanner-setup-issues').hidden = true;
    advancedShortlist=[];
    rejectedReports=[];
    clear(scans);clear(details);clear(output);
    status.textContent=btStatus.textContent='';
    $('bt-download').hidden=true;
    $('bt-copy').hidden=true;
  });
})();
