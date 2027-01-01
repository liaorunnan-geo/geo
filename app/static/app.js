/* GEO 商品知识库 · 前端 SPA（无依赖） */
(function () {
  'use strict';

  const API = '/api';
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const esc = (v) =>
    String(v === null || v === undefined ? '' : v).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));

  const STATUS_LABEL = { draft: '草稿', pending_review: '待审核', verified: '已入库', rejected: '已驳回' };
  const JOB_LABEL = { pending: '排队中', running: '采集中', success: '已完成', failed: '失败' };
  const AUDIT_LABEL = { submit: '提交审核', approve: '审核通过', reject: '驳回', reset: '退回草稿' };
  const JOB_TYPE_LABEL = { question_mining: '问题挖掘', url: '商品链接', text: '文本', pdf: 'PDF', excel: 'Excel/CSV', image: '图片', content_writing: '内容生成' };
  const QQ_FILTER = { intent: '', keyOnly: false, dimension: '' };
  const INTENT_DIMENSIONS = [['task', '任务'], ['scene', '场景'], ['comparison', '比较与决策'], ['emotion', '情感与求助'], ['result', '结果与定义']];
  const UNIT_HINT = { price: '元' };
  /* 模块四：内容生产（跨页面保留工作台状态） */
  const CONTENT_FILTER = { platform: '', persona: '', status: '' };
  const CONTENT_FORM = { productId: '', persona: 'student', platform: '', extra: '', rec: null, questions: [], selected: {}, customizedQuestions: false };
  const CONTENT_SELECTED = new Set();   // 内容页：勾选待批量审核的文章 id
  const BATCH_FORM = { personas: null, platforms: null };
  let BATCH_LAST_HTML = '';
  const ART_STATUS_LABEL = { pending_review: '待人工审核', approved: '审核通过', rejected: '已驳回', draft: '待人工审核' };
  const ART_STATUS_BADGE = { pending_review: 'pending_review', approved: 'approved', rejected: 'rejected', draft: 'draft' };
  const REVIEW_ACTION_LABEL = { submit: '提交审核', approve: '审核通过', reject: '驳回', resubmit: '重新提交审核' };
  /* 模块六：发布中心 */
  const PUB_FILTER = { status: '' };
  const PUB_SELECTED = new Set();        // 发布页：勾选批量建任务的已通过文章 id
  let SOURCE_PRODUCT = '';
  const SOURCE_TYPES = [['owned', '自有/官方'], ['third_party', '第三方'], ['ugc', 'UGC/平台']];
  const SOURCE_KINDS = [['official_site', '官网'], ['official_store', '官方旗舰店'], ['spec_page', '参数页/说明书'], ['review', '评测/测评'], ['media', '媒体/新闻'], ['encyclopedia', '百科'], ['qa', '问答/社区'], ['ecommerce', '电商'], ['ugc_platform', 'UGC 平台'], ['other', '其他']];
  const SOURCE_STATUSES = [['planned', '计划中'], ['contacted', '已联系'], ['published', '已发布'], ['indexed', '已收录'], ['cited', '被 AI 引用']];
  let PUBLISH_DISABLED = {};
  /* 模块七：效果监测 */
  const EFFECT_FILTER = { productId: '', engine: '', questionId: '', channel: '', dateFrom: '', dateTo: '', publicationId: '' };
  let EFFECT_DATA = null;
  const EFFECT_METRICS = [
    ['brand_mention_rate', '品牌提及率'],
    ['model_mention_rate', '商品型号提及率'],
    ['positive_rate', '正向推荐率'],
    ['negative_rate', '负面提及率'],
    ['first_rate', '首位推荐率'],
    ['official_citation_rate', '官方内容引用率'],
    ['content_citation_rate', '我方内容引用率'],
    ['param_accuracy', '商品参数准确率'],
  ];
  const PUB_STATUS_LABEL = { queued: '待发布', processing: '发布中', published: '已发布', draft_saved: '已存草稿', failed: '发布失败', canceled: '已取消' };
  const PUB_STATUS_BADGE = { queued: 'pending_review', processing: 'pending_review', published: 'approved', draft_saved: 'draft', failed: 'rejected', canceled: 'draft' };
  const PLAN_ACTION_LABEL = {
    open_browser_tab: '打开平台创作页', ensure_login: '确认登录态', choose_channel: '选择发布类型',
    fill_title: '填写标题', fill_body: '填写正文', fill_tags: '填写标签/话题', attach_cover: '封面/配图建议', upload_cover: '上传封面图（本地文件）',
    preview_check: '预览核对', submit_publish: '提交发布（需人工确认）', verify_result: '验证发布结果', report_result: '回填发布结果',
  };

  let META = null;

  async function api(path, opts) {
    opts = opts || {};
    const init = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) {
      if (opts.body instanceof FormData) {
        init.body = opts.body;
      } else {
        init.headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(opts.body);
      }
    }
    const url = path.indexOf('/api') === 0 ? path : API + path;
    const res = await fetch(url, init);
    let data = null;
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (!res.ok) {
      let msg = data && data.detail;
      if (Array.isArray(msg)) msg = msg.map((x) => x.msg || JSON.stringify(x)).join('；');
      throw new Error(msg || ('请求失败（HTTP ' + res.status + '）'));
    }
    return data;
  }

  function toast(msg, type) {
    const el = document.createElement('div');
    el.className = 'toast ' + (type || 'ok');
    el.textContent = msg;
    $('#toast-root').appendChild(el);
    setTimeout(() => {
      el.classList.add('out');
      setTimeout(() => el.remove(), 300);
    }, 2800);
  }

  function fmtTime(iso) {
    if (!iso) return '';
    return String(iso).replace('T', ' ').slice(0, 16);
  }

  function openModal(html) {
    const root = $('#modal-root');
    root.innerHTML = '<div class="modal-mask"><div class="modal">' + html + '</div></div>';
    $('.modal-mask', root).addEventListener('click', (e) => {
      if (e.target === e.currentTarget) closeModal();
    });
  }
  function closeModal() {
    $('#modal-root').innerHTML = '';
  }

  /* ---------------- 路由 ---------------- */
  async function render() {
    if (!META) {
      try { META = await api('/meta'); } catch (e) { $('#app').innerHTML = '<div class="empty-card">无法连接服务：' + esc(e.message) + '</div>'; return; }
    }
    const h = location.hash.replace(/^#\/?/, '');
    let ctx = { name: 'products' };
    if (h.indexOf('products/') === 0) ctx = { name: 'product', id: h.split('/')[1] };
    else if (h.indexOf('jobs') === 0) ctx = { name: 'jobs' };
    else if (h.indexOf('questions') === 0) ctx = { name: 'questions' };
    else if (h.indexOf('ai-analysis') === 0) ctx = { name: 'ai-analysis' };
    else if (h.indexOf('content') === 0) ctx = { name: 'content' };
    else if (h.indexOf('publish') === 0) ctx = { name: 'publish' };
    else if (h.indexOf('effect') === 0) ctx = { name: 'effect' };
    else if (h.indexOf('sources') === 0) ctx = { name: 'sources' };
    $$('.nav-item').forEach((a) =>
      a.classList.toggle('active', a.dataset.nav === (ctx.name === 'product' ? 'products' : ctx.name)));
    try {
      if (ctx.name === 'product') await viewProduct(ctx.id);
      else if (ctx.name === 'jobs') await viewJobs();
      else if (ctx.name === 'questions') await viewQuestions();
      else if (ctx.name === 'ai-analysis') await viewAiAnalysis();
      else if (ctx.name === 'content') await viewContent();
      else if (ctx.name === 'publish') await viewPublish();
      else if (ctx.name === 'effect') await viewEffect();
      else if (ctx.name === 'sources') await viewSources();
      else await viewProducts();
    } catch (e) {
      $('#app').innerHTML = '<div class="empty-card">加载失败：' + esc(e.message) + '</div>';
    }
  }

  /* ---------------- 列表页 ---------------- */
  async function viewProducts() {
    const results = await Promise.all([api('/stats'), api('/products')]);
    const s = results[0], products = results[1];

    const cards = products.map((p) =>
      '<a class="prod-card" href="#/products/' + p.id + '">' +
        '<div class="prod-top"><span class="badge ' + p.status + '">' + (STATUS_LABEL[p.status] || p.status) + '</span>' +
          '<span class="muted small">#' + p.id + '</span></div>' +
        '<div class="prod-name">' + esc(p.name) + '</div>' +
        '<div class="muted small prod-sub">' + esc([p.brand, p.model].filter(Boolean).join(' ') || '品牌/型号待补充') + ' · ' + esc(p.category) + '</div>' +
        '<div class="bar"><div class="bar-in" style="width:' + p.completeness + '%"></div></div>' +
        '<div class="prod-meta"><span>' + p.param_count + ' 条参数</span><span>完整度 ' + p.completeness + '%</span>' +
          (p.verified_count ? '<span>已核对 ' + p.verified_count + '</span>' : '') +
          (p.price ? '<span>¥' + esc(p.price) + '</span>' : '') +
        '</div>' +
      '</a>').join('');

    $('#app').innerHTML =
      '<header class="page-head">' +
        '<div><h1>商品知识库</h1><p class="muted">采集 → AI 提取 → 清洗标准化 → 人工核验 → 入库；每条参数保留数据来源与测试条件</p></div>' +
        '<button class="btn btn-primary" id="btn-new-product">新建商品</button>' +
      '</header>' +
      '<section class="stats-grid">' +
        '<div class="stat"><div class="stat-num">' + s.products_total + '</div><div class="stat-label">商品总数</div></div>' +
        '<div class="stat"><div class="stat-num">' + (s.products_by_status.pending_review || 0) + '</div><div class="stat-label">待审核</div></div>' +
        '<div class="stat"><div class="stat-num">' + (s.products_by_status.verified || 0) + '</div><div class="stat-label">已入库</div></div>' +
        '<div class="stat"><div class="stat-num">' + s.params_total + '</div><div class="stat-label">参数总数（已核对 ' + s.params_verified + '）</div></div>' +
        '<div class="stat"><div class="stat-num">' + s.jobs_total + '</div><div class="stat-label">采集任务' + (s.jobs_running ? '（进行中 ' + s.jobs_running + '）' : '') + '</div></div>' +
        '<div class="stat"><div class="stat-num">' + (s.questions_total || 0) + '</div><div class="stat-label">用户问题（重点 ' + (s.questions_key || 0) + '）</div></div>' +
        '<div class="stat"><div class="stat-num">' + (s.ai_runs_total || 0) + '</div><div class="stat-label">AI 推荐分析</div></div>' +
        '<div class="stat"><div class="stat-num">' + (s.articles_total || 0) + '</div><div class="stat-label">内容文章</div></div>' +
        '<div class="stat"><div class="stat-num">' + (s.publications_published || 0) + ' / ' + (s.publications_total || 0) + '</div><div class="stat-label">发布（已发布/任务）</div></div>' +
      '</section>' +
      '<section class="card collect-card">' +
        '<div class="collect-head"><h2>信息采集</h2>' +
          '<span class="muted small">商品链接 / 文本 / PDF / Excel / 图片 → 采集 Agent 提取 → 生成待核验草稿</span></div>' +
        '<div class="tabs">' +
          '<button class="tab active" data-tab="url">商品链接</button>' +
          '<button class="tab" data-tab="text">粘贴文本</button>' +
          '<button class="tab" data-tab="file">上传文件</button>' +
        '</div>' +
        '<div class="tab-body" data-body="url">' +
          '<div class="row"><input id="in-url" class="grow" placeholder="粘贴商品详情页链接（京东 / 淘宝 / 天猫 / 品牌官网…）">' +
            '<button class="btn btn-primary" id="btn-collect-url">开始采集</button></div>' +
          '<p class="hint">采集 Agent 将抓取页面文本并抽取参数；电商页有反爬时，请用浏览器打开商品页复制全文，改用「粘贴文本」。</p>' +
        '</div>' +
        '<div class="tab-body hidden" data-body="text">' +
          '<textarea id="in-text" rows="5" placeholder="粘贴从商品详情页 / 产品规格书复制的文本…"></textarea>' +
          '<div class="row end"><button class="btn btn-primary" id="btn-collect-text">开始提取</button></div>' +
        '</div>' +
        '<div class="tab-body hidden" data-body="file">' +
          '<div class="row"><input type="file" id="in-file" class="grow" accept=".pdf,.xlsx,.csv,.png,.jpg,.jpeg,.webp">' +
            '<button class="btn btn-primary" id="btn-collect-file">上传并提取</button></div>' +
          '<p class="hint">支持说明书 PDF、规格表 Excel / CSV、宣传图（图片提取需服务器 .env 配置多模态 LLM）。</p>' +
        '</div>' +
        '<div id="job-live" class="job-live hidden"></div>' +
      '</section>' +
      '<section>' +
        '<div class="section-head"><h2>商品列表</h2><span class="muted small">共 ' + products.length + ' 个</span></div>' +
        (products.length ? '<div class="prod-grid">' + cards + '</div>'
          : '<div class="empty-card">还没有商品。点击右上角「新建商品」手工录入，或用上方采集入口从链接 / 文本 / 文件自动生成。</div>') +
      '</section>';

    $('#btn-new-product').addEventListener('click', () => openProductModal(null));

    $$('.tab').forEach((tab) => tab.addEventListener('click', () => {
      $$('.tab').forEach((t) => t.classList.toggle('active', t === tab));
      $$('.tab-body').forEach((b) => b.classList.toggle('hidden', b.dataset.body !== tab.dataset.tab));
    }));

    $('#btn-collect-url').addEventListener('click', async () => {
      const el = $('#in-url');
      const v = el.value.trim();
      if (!v) return toast('请先粘贴商品链接', 'warn');
      try {
        const r = await api('/collect', { method: 'POST', body: { input_type: 'url', value: v } });
        pollJob(r.id);
      } catch (e) { toast(e.message, 'err'); }
    });

    $('#btn-collect-text').addEventListener('click', async () => {
      const el = $('#in-text');
      const v = el.value.trim();
      if (!v) return toast('请先粘贴商品文本', 'warn');
      el.value = '';
      try {
        const r = await api('/collect', { method: 'POST', body: { input_type: 'text', value: v } });
        pollJob(r.id);
      } catch (e) { toast(e.message, 'err'); }
    });

    $('#btn-collect-file').addEventListener('click', async () => {
      const f = $('#in-file').files[0];
      if (!f) return toast('请先选择文件', 'warn');
      const fd = new FormData();
      fd.append('file', f);
      try {
        const r = await api('/collect/upload', { method: 'POST', body: fd });
        $('#in-file').value = '';
        pollJob(r.id);
      } catch (e) { toast(e.message, 'err'); }
    });
  }

  async function pollJob(jobId, boxSel) {
    const box = $(boxSel || '#job-live');
    if (!box) return;
    box.classList.remove('hidden');
    box.innerHTML = '<div class="job-live-head"><span class="badge job-running">执行中</span><span class="muted small">任务 #' + jobId + '</span></div>';
    const started = Date.now();
    while (Date.now() - started < 150000) {
      let j;
      try { j = await api('/jobs/' + jobId); } catch (e) { toast(e.message, 'err'); return; }
      box.innerHTML =
        '<div class="job-live-head">' +
          '<span class="badge job-' + j.status + '">' + (JOB_LABEL[j.status] || j.status) + '</span>' +
          '<span class="muted small">任务 #' + j.id + ' · ' + esc(JOB_TYPE_LABEL[j.input_type] || j.input_type) + ' · ' + esc(j.input_summary) + '</span>' +
        '</div>' +
        '<pre class="job-log">' + esc(j.log || '等待执行…') + '</pre>';
      if (j.status === 'success') {
        const isMining = j.input_type === 'question_mining';
        toast(isMining ? '问题挖掘完成，已更新问题库' : '采集完成，已生成待核验草稿');
        const target = j.product_id ? '#/products/' + j.product_id : '#/products';
        setTimeout(() => { if (location.hash === target) render(); else location.hash = target; }, 700);
        return j;
      }
      if (j.status === 'failed') {
        toast('采集失败，详见任务日志', 'err');
        return j;
      }
      await new Promise((r) => setTimeout(r, 1000));
    }
    toast('任务仍在后台运行，可稍后在「采集任务」查看', 'warn');
  }

  /* ---------------- 新建 / 编辑基础信息 ---------------- */
  function openProductModal(p) {
    const isEdit = !!p;
    openModal(
      '<h3>' + (isEdit ? '编辑基础信息' : '新建商品') + '</h3>' +
      '<div class="form-grid">' +
        '<label>商品名称<input id="m-name" value="' + esc(isEdit ? p.name : '') + '" placeholder="如：美的落地电风扇 SAE40"></label>' +
        '<label>品牌<input id="m-brand" value="' + esc(isEdit ? p.brand : '') + '"></label>' +
        '<label>型号<input id="m-model" value="' + esc(isEdit ? p.model : '') + '"></label>' +
        '<label>售价（元）<input id="m-price" value="' + esc(isEdit ? p.price : '') + '"></label>' +
        '<label>上市时间<input id="m-release" value="' + esc(isEdit ? p.release_date : '') + '" placeholder="如 2024-03"></label>' +
        '<label>类别<input id="m-category" value="' + esc(isEdit ? p.category : '电风扇') + '"></label>' +
      '</div>' +
      '<div class="modal-actions">' +
        '<button class="btn" id="m-cancel">取消</button>' +
        '<button class="btn btn-primary" id="m-save">' + (isEdit ? '保存' : '创建') + '</button>' +
      '</div>');
    $('#m-cancel').addEventListener('click', closeModal);
    $('#m-save').addEventListener('click', async () => {
      const body = {
        name: $('#m-name').value.trim(),
        brand: $('#m-brand').value.trim(),
        model: $('#m-model').value.trim(),
        price: $('#m-price').value.trim(),
        release_date: $('#m-release').value.trim(),
        category: $('#m-category').value.trim() || '电风扇',
      };
      if (!body.name) return toast('请填写商品名称', 'warn');
      try {
        if (isEdit) {
          await api('/products/' + p.id, { method: 'PATCH', body: body });
          toast('已保存');
          closeModal();
          render();
        } else {
          const created = await api('/products', { method: 'POST', body: body });
          toast('商品已创建');
          closeModal();
          location.hash = '#/products/' + created.id;
        }
      } catch (e) { toast(e.message, 'err'); }
    });
  }

  /* ---------------- 详情页 ---------------- */
  function paramRow(prm) {
    const st = prm.verify_status || (prm.verified ? 'verified' : 'pending');
    const stBadge = prm.conflict_flag || st === 'conflict'
      ? '<span class="badge rejected" title="同条件出现不同数值，待人工核验">冲突</span> '
      : (prm.verified ? '<span class="badge verified">已核验</span> ' : '<span class="badge pending_review">待核验</span> ');
    const rawU = (prm.raw_unit && prm.raw_unit !== prm.unit) ? '<span class="muted small">（原文单位 ' + esc(prm.raw_unit) + '）</span>' : '';
    return '<tr data-pid="' + prm.id + '"' + (prm.conflict_flag ? ' class="row-conflict"' : '') + '>' +
      '<td class="p-key">' + esc(prm.key) + '<div class="muted small">v' + (prm.version || 1) + '</div></td>' +
      '<td class="p-val">' + esc(prm.value) + (prm.unit ? ' <span class="unit">' + esc(prm.unit) + '</span>' : '') + rawU +
        (prm.evidence_quote ? '<div class="muted small" title="原文证据">证据：' + esc((prm.evidence_quote || '').slice(0, 60)) + '</div>' : '') + '</td>' +
      '<td class="p-src">' + (prm.source ? esc(prm.source) : '<span class="muted">—</span>') +
        (prm.source_url ? '<div><a class="small" href="' + esc(prm.source_url) + '" target="_blank" rel="noopener">来源链接</a></div>' : '') + '</td>' +
      '<td class="p-cond">' + (prm.test_conditions ? esc(prm.test_conditions) : '<span class="muted">未标注</span>') + '</td>' +
      '<td>' + stBadge + '<input type="checkbox" class="chk-verify" ' + (prm.verified ? 'checked' : '') + ' title="人工核对确认"></td>' +
      '<td class="p-actions"><button class="btn btn-sm btn-edit">编辑</button> <button class="btn btn-sm btn-del">删除</button></td>' +
    '</tr>';
  }

  function editRowHtml(prm) {
    return '<td><input class="e-key" value="' + esc(prm.key) + '"></td>' +
      '<td><div class="e-row"><input class="e-val" value="' + esc(prm.value) + '"><input class="e-unit" value="' + esc(prm.unit) + '" placeholder="单位"></div></td>' +
      '<td><input class="e-src" value="' + esc(prm.source) + '" placeholder="数据来源">' +
        '<input class="e-ev" value="' + esc(prm.evidence_quote || '') + '" placeholder="原文证据" style="margin-top:4px;width:100%"></td>' +
      '<td><input class="e-cond" value="' + esc(prm.test_conditions) + '" placeholder="未标注留空"></td>' +
      '<td>—</td>' +
      '<td class="p-actions"><button class="btn btn-sm btn-primary btn-save-edit">保存</button> <button class="btn btn-sm btn-cancel-edit">取消</button></td>';
  }

  function qItemHtml(q) {
    const srcLabel = q.source === 'llm' ? 'LLM' : q.source === 'rule' ? '规则' : '手动';
    return '<div class="q-item' + (q.is_key ? ' is-key' : '') + '" data-qid="' + q.id + '">' +
      '<span class="q-intent">' + esc(q.intent) + '</span>' +
      '<span class="q-text">' + esc(q.question) + '</span>' +
      '<span class="q-adv muted small">' + (q.advantage ? '契合：' + esc(q.advantage) : '') + '</span>' +
      '<span class="q-score" title="热度×匹配度">' + (q.priority || 0) + '</span>' +
      '<span class="muted small">' + srcLabel + '</span>' +
      '<span class="q-ops">' +
        '<label class="q-key-toggle" title="设为重点问题（5~10 个）"><input type="checkbox" class="chk-qkey"' + (q.is_key ? ' checked' : '') + '> 重点</label>' +
        '<button class="btn btn-sm btn-qedit">编辑</button>' +
        '<button class="btn btn-sm btn-qdel">删</button>' +
      '</span>' +
    '</div>';
  }

  function qSectionHtml(qres) {
    const qs = qres.questions || [];
    const keyQs = qs.filter((q) => q.is_key);
    const otherQs = qs.filter((q) => !q.is_key);
    let body;
    if (!qs.length) {
      body = '<div class="q-empty muted small">还没有问题库。点击「AI 挖掘问题」：基于商品知识库调用 LLM，生成 30~50 个消费者会问 AI 的问题（覆盖 价格 / 静音 / 节能 / 场景 / 对比 / 选购 / 功能 七类意图），并自动挑出最匹配本品优势的 5~10 个重点问题。</div>';
    } else {
      body =
        (keyQs.length ? '<div class="qkey-block"><div class="qkey-title">★ 重点问题（最匹配本品优势，' + keyQs.length + ' 个）</div>' + keyQs.map(qItemHtml).join('') + '</div>' : '') +
        (otherQs.length ? '<div class="q-all-title muted small">其他候选问题（' + otherQs.length + ' 个）</div>' + otherQs.map(qItemHtml).join('') : '');
    }
    return '<section class="card qcard">' +
      '<div class="cat-head qhead">' +
        '<h3>用户问题挖掘 <span class="qsub muted small">消费者会问 AI 的问题</span></h3>' +
        '<span class="muted small">共 ' + qs.length + ' 个 · 重点 ' + keyQs.length + ' 个</span>' +
        '<span class="grow"></span>' +
        '<button class="btn btn-sm" id="btn-add-question">手动添加</button>' +
        '<button class="btn btn-sm btn-primary" id="btn-mine">AI 挖掘问题</button>' +
        (qs.length ? '<button class="btn btn-sm btn-danger-ghost" id="btn-clear-questions">清空</button>' : '') +
      '</div>' +
      '<div id="mine-live" class="job-live hidden"></div>' +
      body +
    '</section>';
  }

  function openQuestionModal(p, q) {
    const isEdit = !!q;
    const intents = (META.question_intents || []).map((i) =>
      '<option' + (isEdit && q.intent === i ? ' selected' : '') + '>' + esc(i) + '</option>').join('');
    openModal(
      '<h3>' + (isEdit ? '编辑问题' : '手动添加问题') + '</h3>' +
      '<div class="form-grid" style="grid-template-columns:1fr">' +
        '<label>意图（用户目的）<select id="q-intent">' + intents + '</select></label>' +
        '<label>问题（消费者会怎么问 AI）<textarea id="q-text" rows="2">' + esc(isEdit ? q.question : '') + '</textarea></label>' +
        '<label>对应本品优势 / 参数（知识库事实）<input id="q-adv" value="' + esc(isEdit ? q.advantage : '') + '" placeholder="如：噪声 65 dB / 3 档风速 / 售价 299 元"></label>' +
        '<label>备注 / 为什么消费者会问<input id="q-why" value="' + esc(isEdit ? q.rationale : '') + '"></label>' +
        '<div class="row">' +
          '<label style="flex:0 0 120px">优先级（0-100）<input id="q-pri" type="number" min="0" max="100" value="' + (isEdit ? q.priority : 70) + '"></label>' +
          '<label class="qkey-check"><input type="checkbox" id="q-key"' + (isEdit && q.is_key ? ' checked' : '') + '> 标为重点问题（最匹配本品优势）</label>' +
        '</div>' +
      '</div>' +
      '<div class="modal-actions">' +
        '<button class="btn" id="q-cancel">取消</button>' +
        '<button class="btn btn-primary" id="q-save">' + (isEdit ? '保存' : '添加') + '</button>' +
      '</div>');
    $('#q-cancel').addEventListener('click', closeModal);
    $('#q-save').addEventListener('click', async () => {
      const body = {
        intent: $('#q-intent').value,
        question: $('#q-text').value.trim(),
        advantage: $('#q-adv').value.trim(),
        rationale: $('#q-why').value.trim(),
        priority: parseInt($('#q-pri').value || '70', 10),
        is_key: $('#q-key').checked,
      };
      if (!body.question) return toast('请填写问题', 'warn');
      try {
        if (isEdit) await api('/questions/' + q.id, { method: 'PATCH', body: body });
        else await api('/products/' + p.id + '/questions', { method: 'POST', body: body });
        toast(isEdit ? '已保存' : '已添加');
        closeModal();
        render();
      } catch (e) { toast(e.message, 'err'); }
    });
  }

  async function viewProduct(id) {
    const res = await Promise.all([api('/products/' + id), api('/products/' + id + '/questions')]);
    const p = res[0], qres = res[1];
    const groups = {};
    META.categories.forEach((c) => { groups[c.category] = []; });
    p.params.forEach((prm) => {
      if (!groups[prm.category]) groups[prm.category] = [];
      groups[prm.category].push(prm);
    });

    let auditButtons = '';
    if (p.status === 'verified') auditButtons = '<button class="btn" data-act="reset">退回草稿</button>';
    else if (p.status === 'pending_review') auditButtons =
      '<button class="btn btn-ok" data-act="approve">通过入库</button><button class="btn btn-danger" data-act="reject">驳回</button>';
    else if (p.status === 'rejected') auditButtons = '<button class="btn btn-primary" data-act="submit">重新提交审核</button>';
    else auditButtons = '<button class="btn btn-primary" data-act="submit">提交审核</button>';

    const sections = META.categories.map(({ category, fields }) => {
      const rows = groups[category] || [];
      const opts = fields.map((f) => '<option value="' + esc(f.key) + '">').join('');
      return '<section class="card cat-card">' +
        '<div class="cat-head"><h3>' + esc(category) + '</h3><span class="muted small">' + rows.length + ' 条</span></div>' +
        '<div class="tbl-wrap"><table class="tbl">' +
          '<thead><tr><th style="width:110px">参数</th><th style="width:170px">参数值</th><th>数据来源</th>' +
          '<th style="width:180px">测试条件</th><th style="width:48px">核对</th><th style="width:118px"></th></tr></thead>' +
          '<tbody>' + (rows.length ? rows.map(paramRow).join('') : '<tr><td colspan="6" class="empty-row">暂无参数，可在下方添加</td></tr>') + '</tbody>' +
        '</table></div>' +
        '<div class="add-param" data-add-cat="' + esc(category) + '">' +
          '<input class="ap-key" list="dl-' + esc(category) + '" placeholder="参数名"><datalist id="dl-' + esc(category) + '">' + opts + '</datalist>' +
          '<input class="ap-val" placeholder="参数值">' +
          '<input class="ap-unit" placeholder="单位">' +
          '<input class="ap-src" placeholder="数据来源（原文/出处）">' +
          '<input class="ap-cond" placeholder="测试条件（未标注留空）">' +
          '<input class="ap-ev" placeholder="原文证据（来源为空时必填）">' +
          '<button class="btn btn-sm btn-primary btn-add-param">添加</button>' +
        '</div>' +
      '</section>';
    }).join('');

    $('#app').innerHTML =
      '<div class="crumbs"><a href="#/products">← 返回商品知识库</a></div>' +
      '<header class="detail-head">' +
        '<div>' +
          '<h1>' + esc(p.name) + '</h1>' +
          '<div class="detail-sub">' +
            '<span class="badge ' + p.status + '">' + (STATUS_LABEL[p.status] || p.status) + '</span>' +
            '<span class="muted small">#' + p.id + ' · ' + esc(p.category) + '</span>' +
            (p.brand ? '<span class="muted small">品牌：' + esc(p.brand) + '</span>' : '') +
            (p.model ? '<span class="muted small">型号：' + esc(p.model) + '</span>' : '') +
            (p.price ? '<span class="muted small">售价：¥' + esc(p.price) + '</span>' : '') +
            (p.release_date ? '<span class="muted small">上市：' + esc(p.release_date) + '</span>' : '') +
          '</div>' +
        '</div>' +
        '<div class="detail-actions">' + auditButtons +
          '<button class="btn" id="btn-edit-info">编辑基础信息</button>' +
          '<button class="btn btn-danger-ghost" id="btn-del-product">删除</button>' +
        '</div>' +
      '</header>' +
      '<section class="card comp-card">' +
        '<div class="comp-line"><span>知识完整度</span>' +
          '<div class="bar grow"><div class="bar-in" style="width:' + p.completeness + '%"></div></div><b>' + p.completeness + '%</b></div>' +
        '<div class="comp-sub muted small">共 ' + p.param_count + ' 条参数，已人工核对 ' + p.verified_count + ' 条。原文未标注的测试条件保持空值（显示「未标注」），不补造。</div>' +
      '</section>' +
      sections +
      '<section class="card">' +
        '<div class="cat-head"><h3>证据与证明材料</h3><span class="muted small">' + p.evidence.length + ' 项</span></div>' +
        (p.evidence.length ? '<ul class="ev-list">' + p.evidence.map((e) =>
          '<li><span class="tag">' + esc(e.type) + '</span><span class="ev-title">' + esc(e.title || '—') + '</span>' +
          (e.url ? '<a class="small" href="' + esc(e.url) + '" target="_blank" rel="noopener">' + esc(e.url) + '</a>' : '') +
          (e.note ? '<span class="muted small">' + esc(e.note) + '</span>' : '') +
          '<button class="btn btn-sm btn-del-evidence" data-id="' + e.id + '">删除</button></li>').join('') + '</ul>'
          : '<p class="muted small">暂无证明材料</p>') +
        '<div class="ev-add">' +
          '<select id="ev-type"><option>产品说明书</option><option>检测报告</option><option>实测数据</option>' +
            '<option>真实用户评价</option><option>商品链接</option><option>规格表</option><option>宣传图片</option><option>其他</option></select>' +
          '<input id="ev-title" placeholder="标题">' +
          '<input id="ev-url" placeholder="链接（可选）">' +
          '<input id="ev-note" placeholder="备注">' +
          '<button class="btn btn-sm btn-primary" id="btn-add-evidence">添加</button>' +
        '</div>' +
      '</section>' +
      qSectionHtml(qres) +
      '<section class="card">' +
        '<div class="cat-head"><h3>审核记录</h3></div>' +
        (p.audits.length ? '<ul class="audit-list">' + p.audits.map((a) =>
          '<li><span class="tag">' + esc(AUDIT_LABEL[a.action] || a.action) + '</span>' + esc(a.detail || '') +
          '<span class="muted small">· ' + fmtTime(a.created_at) + '</span></li>').join('') + '</ul>'
          : '<p class="muted small">暂无审核记录</p>') +
      '</section>';

    bindDetail(p, qres);
  }

  function bindDetail(p, qres) {
    $$('[data-act]', $('#app')).forEach((btn) => btn.addEventListener('click', async () => {
      try {
        await api('/products/' + p.id + '/audit', { method: 'POST', body: { action: btn.dataset.act } });
        toast('状态已更新');
        render();
      } catch (e) { toast(e.message, 'err'); }
    }));

    $('#btn-edit-info').addEventListener('click', () => openProductModal(p));
    $('#btn-del-product').addEventListener('click', async () => {
      if (!confirm('确认删除该商品及其全部参数、证据材料？此操作不可恢复。')) return;
      try {
        await api('/products/' + p.id, { method: 'DELETE' });
        toast('已删除');
        location.hash = '#/products';
      } catch (e) { toast(e.message, 'err'); }
    });

    $$('tr[data-pid]', $('#app')).forEach((tr) => {
      const prm = p.params.find((x) => x.id === Number(tr.dataset.pid));
      if (!prm) return;

      const chk = $('.chk-verify', tr);
      if (chk) chk.addEventListener('change', async () => {
        try {
          await api('/params/' + prm.id, { method: 'PATCH', body: { verified: chk.checked } });
          toast('「' + prm.key + '」' + (chk.checked ? '已核对' : '已取消核对'));
          render();
        } catch (e) { toast(e.message, 'err'); chk.checked = !chk.checked; }
      });

      const btnEdit = $('.btn-edit', tr);
      if (btnEdit) btnEdit.addEventListener('click', () => {
        tr.innerHTML = editRowHtml(prm);
        $('.btn-cancel-edit', tr).addEventListener('click', render);
        $('.btn-save-edit', tr).addEventListener('click', async () => {
          const body = {
            key: $('.e-key', tr).value.trim(),
            value: $('.e-val', tr).value.trim(),
            unit: $('.e-unit', tr).value.trim(),
            source: $('.e-src', tr).value.trim(),
            evidence_quote: $('.e-ev', tr).value.trim(),
            test_conditions: $('.e-cond', tr).value.trim(),
          };
          if (!body.key) return toast('参数名不能为空', 'warn');
          try {
            await api('/params/' + prm.id, { method: 'PATCH', body: body });
            toast('已保存');
            render();
          } catch (e) { toast(e.message, 'err'); }
        });
      });

      const btnDel = $('.btn-del', tr);
      if (btnDel) btnDel.addEventListener('click', async () => {
        if (!confirm('删除参数「' + prm.key + '」？')) return;
        try {
          await api('/params/' + prm.id, { method: 'DELETE' });
          render();
        } catch (e) { toast(e.message, 'err'); }
      });
    });

    $$('.add-param', $('#app')).forEach((box) => {
      $('.btn-add-param', box).addEventListener('click', async () => {
        const body = {
          category: box.dataset.addCat,
          key: $('.ap-key', box).value.trim(),
          value: $('.ap-val', box).value.trim(),
          unit: $('.ap-unit', box).value.trim(),
          source: $('.ap-src', box).value.trim(),
          evidence_quote: $('.ap-ev', box).value.trim(),
          test_conditions: $('.ap-cond', box).value.trim(),
        };
        if (!body.key || !body.value) return toast('参数名和参数值必填', 'warn');
        try {
          await api('/products/' + p.id + '/params', { method: 'POST', body: body });
          toast('已添加');
          render();
        } catch (e) { toast(e.message, 'err'); }
      });
    });

    $('#btn-add-evidence').addEventListener('click', async () => {
      const body = {
        type: $('#ev-type').value,
        title: $('#ev-title').value.trim(),
        url: $('#ev-url').value.trim(),
        note: $('#ev-note').value.trim(),
      };
      if (!body.title && !body.url) return toast('请填写标题或链接', 'warn');
      try {
        await api('/products/' + p.id + '/evidence', { method: 'POST', body: body });
        toast('已添加证明材料');
        render();
      } catch (e) { toast(e.message, 'err'); }
    });

    $$('.btn-del-evidence', $('#app')).forEach((btn) => btn.addEventListener('click', async () => {
      if (!confirm('删除该证明材料？')) return;
      try {
        await api('/evidence/' + btn.dataset.id, { method: 'DELETE' });
        render();
      } catch (e) { toast(e.message, 'err'); }
    }));

    // 用户问题挖掘（模块二）
    const mineBtn = $('#btn-mine');
    if (mineBtn) mineBtn.addEventListener('click', async () => {
      mineBtn.disabled = true;
      try {
        const r = await api('/products/' + p.id + '/questions/generate', { method: 'POST', body: {} });
        pollJob(r.job_id, '#mine-live');
      } catch (e) { toast(e.message, 'err'); }
      setTimeout(() => { mineBtn.disabled = false; }, 3000);
    });
    const addQBtm = $('#btn-add-question');
    if (addQBtm) addQBtm.addEventListener('click', () => openQuestionModal(p, null));
    const clearQBtm = $('#btn-clear-questions');
    if (clearQBtm) clearQBtm.addEventListener('click', async () => {
      if (!confirm('确认清空本商品的全部用户问题？（不可恢复）')) return;
      try { await api('/products/' + p.id + '/questions', { method: 'DELETE' }); toast('已清空'); render(); }
      catch (e) { toast(e.message, 'err'); }
    });
    $$('.q-item', $('#app')).forEach((row) => {
      const q = (qres.questions || []).find((x) => x.id === Number(row.dataset.qid));
      if (!q) return;
      const chk = $('.chk-qkey', row);
      if (chk) chk.addEventListener('change', async (ev) => {
        const on = ev.target.checked;
        try {
          await api('/questions/' + q.id, { method: 'PATCH', body: { is_key: on } });
          toast(on ? '已设为重点问题' : '已取消重点');
          render();
        } catch (e) { toast(e.message, 'err'); ev.target.checked = !on; }
      });
      const btnEdit = $('.btn-qedit', row);
      if (btnEdit) btnEdit.addEventListener('click', () => openQuestionModal(p, q));
      const btnDel = $('.btn-qdel', row);
      if (btnDel) btnDel.addEventListener('click', async () => {
        if (!confirm('删除问题「' + q.question + '」？')) return;
        try { await api('/questions/' + q.id, { method: 'DELETE' }); render(); }
        catch (e) { toast(e.message, 'err'); }
      });
    });
  }

  /* ---------------- 任务页 ---------------- */
  async function viewJobs() {
    const jobs = await api('/jobs');
    $('#app').innerHTML =
      '<header class="page-head">' +
        '<div><h1>采集任务</h1><p class="muted">采集 Agent 的任务记录（链接抓取 / 文本提取 / PDF·Excel·图片解析）</p></div>' +
        '<button class="btn" id="btn-refresh-jobs">刷新</button>' +
      '</header>' +
      (jobs.length ? '<div class="job-list">' + jobs.map((j) =>
        '<div class="card job-card">' +
          '<div class="job-card-head">' +
            '<span class="badge job-' + j.status + '">' + (JOB_LABEL[j.status] || j.status) + '</span>' +
            '<span class="job-title">#' + j.id + ' · ' + esc(JOB_TYPE_LABEL[j.input_type] || j.input_type) + ' · ' + esc(j.input_summary) + '</span>' +
            '<span class="muted small">' + fmtTime(j.created_at) + '</span>' +
            (j.product_id ? '<a class="small" href="#/products/' + j.product_id + '">查看商品 #' + j.product_id + '</a>' : '') +
          '</div>' +
          '<pre class="job-log">' + esc(j.log || '（无日志）') + '</pre>' +
        '</div>').join('') + '</div>'
        : '<div class="empty-card">暂无采集任务</div>');
    $('#btn-refresh-jobs').addEventListener('click', render);
  }

  /* ---------------- 用户问题库（模块二） ---------------- */
  async function viewQuestions() {
    const res = await Promise.all([api('/stats'), api('/questions')]);
    const stats = res[0], all = res[1];
    const intents = META.question_intents || [];
    const counts = {};
    all.forEach((q) => { counts[q.intent] = (counts[q.intent] || 0) + 1; });
    const dimCounts = {};
    all.forEach((q) => { const d = q.intent_dimension || 'task'; dimCounts[d] = (dimCounts[d] || 0) + 1; });
    const filtered = all.filter((q) =>
      (!QQ_FILTER.intent || q.intent === QQ_FILTER.intent) &&
      (!QQ_FILTER.dimension || (q.intent_dimension || 'task') === QQ_FILTER.dimension) &&
      (!QQ_FILTER.keyOnly || q.is_key));
    const keyList = filtered.filter((q) => q.is_key);
    const otherList = filtered.filter((q) => !q.is_key);
    const covered = intents.filter((i) => counts[i]).length;
    const dimCovered = INTENT_DIMENSIONS.filter(([k]) => dimCounts[k]).length;
    const prods = new Set(all.map((q) => q.product_id)).size;

    const row = (q) =>
      '<div class="q-item' + (q.is_key ? ' is-key' : '') + '">' +
        '<a class="small qrow-prod" href="#/products/' + q.product_id + '" title="' + esc(q.product_name || '') + '">' + esc(q.product_name || ('#' + q.product_id)) + '</a>' +
        '<span class="q-intent">' + esc(q.intent) + '</span>' +
        '<span class="q-dim" title="' + esc((q.content_form || '') + ' · 建议渠道：' + (q.channel_suggestion || '')) + '">' + esc(q.intent_dimension_label || q.intent_dimension || '任务') + '</span>' +
        '<span class="q-text">' + esc(q.question) + '</span>' +
        '<span class="q-adv muted small">' + (q.advantage ? '契合：' + esc(q.advantage) : '') + '</span>' +
        '<span class="q-score">' + (q.priority || 0) + '</span>' +
      '</div>';

    $('#app').innerHTML =
      '<header class="page-head">' +
        '<div><h1>用户问题库</h1><p class="muted">消费者会问 AI 的问题（按购买意图分类）· 第一轮 30~50 个候选，选出 5~10 个最匹配产品优势的重点问题</p></div>' +
        '<a class="btn" href="#/products">去商品知识库挖掘 →</a>' +
      '</header>' +
      '<section class="stats-grid">' +
        '<div class="stat"><div class="stat-num">' + all.length + '</div><div class="stat-label">问题总数</div></div>' +
        '<div class="stat"><div class="stat-num">' + (stats.questions_key || 0) + '</div><div class="stat-label">重点问题（5~10）</div></div>' +
        '<div class="stat"><div class="stat-num">' + covered + '/' + intents.length + '</div><div class="stat-label">覆盖意图</div></div>' +
        '<div class="stat"><div class="stat-num">' + dimCovered + '/' + INTENT_DIMENSIONS.length + '</div><div class="stat-label">覆盖五维意图词</div></div>' +
        '<div class="stat"><div class="stat-num">' + prods + '</div><div class="stat-label">涉及商品</div></div>' +
      '</section>' +
      '<section class="card">' +
        '<div class="q-filters">' +
          '<select id="qq-intent"><option value="">全部意图（' + all.length + '）</option>' +
            intents.map((i) => '<option value="' + esc(i) + '"' + (QQ_FILTER.intent === i ? ' selected' : '') + '>' + esc(i) + '（' + (counts[i] || 0) + '）</option>').join('') +
          '</select>' +
          '<select id="qq-dimension"><option value="">全部五维意图（' + all.length + '）</option>' +
            INTENT_DIMENSIONS.map(([k, label]) => '<option value="' + k + '"' + (QQ_FILTER.dimension === k ? ' selected' : '') + '>' + label + '（' + (dimCounts[k] || 0) + '）</option>').join('') +
          '</select>' +
          '<label class="q-check"><input type="checkbox" id="qq-keyonly"' + (QQ_FILTER.keyOnly ? ' checked' : '') + '> 仅看重点问题</label>' +
          '<span class="muted small">当前显示 ' + filtered.length + ' 个</span>' +
        '</div>' +
        (filtered.length ?
          (keyList.length ? '<div class="qkey-block"><div class="qkey-title">★ 重点问题（' + keyList.length + ' 个）</div>' + keyList.map(row).join('') + '</div>' : '') +
          (otherList.length ? '<div class="q-all-title muted small">其他候选问题（' + otherList.length + ' 个）</div>' + otherList.map(row).join('') : '')
          : '<div class="q-empty muted small">' + (all.length ? '当前筛选条件下没有问题' : '问题库还是空的。去「商品知识库」打开一个商品，点「AI 挖掘问题」生成。') + '</div>') +
      '</section>';
    $('#qq-intent').addEventListener('change', (e) => { QQ_FILTER.intent = e.target.value; render(); });
    $('#qq-dimension').addEventListener('change', (e) => { QQ_FILTER.dimension = e.target.value; render(); });
    $('#qq-keyonly').addEventListener('change', (e) => { QQ_FILTER.keyOnly = e.target.checked; render(); });
  }

  /* ---------------- AI 推荐分析（模块三） ---------------- */
  function engCls(e) {
    if (e === '豆包') return 'eng-doubao';
    if (e === 'DeepSeek') return 'eng-deepseek';
    if (e === 'Kimi') return 'eng-kimi';
    return 'eng-other';
  }

  function hBars(items) {
    if (!items || !items.length) return '<div class="muted small">暂无数据</div>';
    const max = items[0].count || 1;
    return items.map((it) =>
      '<div class="hbar"><span class="hbar-name" title="' + esc(it.name) + '">' + esc(it.name) + '</span>' +
      '<div class="hbar-track"><div class="hbar-fill" style="width:' + Math.max(6, Math.round(it.count * 100 / max)) + '%"></div></div>' +
      '<span class="hbar-val">' + it.count + '</span></div>').join('');
  }

  function aiRunCard(r) {
    const recs = r.recommendations || [];
    const cits = r.citations || [];
    const evid = r.evidence || [];
    const miss = r.missing_info || [];
    return '<div class="card ai-run-card">' +
      '<div class="ai-run-head">' +
        '<span class="eng-badge ' + engCls(r.engine) + '">' + esc(r.engine) + '</span>' +
        (r.search_enabled ? '<span class="tag-soft">联网搜索</span>' : '') +
        '<span class="ai-q">' + esc(r.question) + '</span>' +
        '<span class="muted small">#' + r.id + ' · ' + fmtTime(r.created_at) + '</span>' +
        (r.our_mentioned ? '<span class="badge verified">提到目标型号</span>' : '<span class="badge draft">未提目标型号</span>') +
        '<span class="tag-soft">' + (r.phase === 'post' ? '发布后复测' : '基线') + '</span>' +
        '<span class="tag-soft" title="同问题同引擎同阶段的第几次重复采样">第 ' + esc(String(r.sample_index || 1)) + ' 次采样</span>' +
        '<span class="tag-soft" title="采样来源">' + (r.source === 'api' ? 'API 采样' : (r.source === 'manual' ? '人工录入' : (r.source === 'sampler' ? '自动采样' : '浏览器采样'))) + '</span>' +
        (r.question_id ? '<span class="tag-soft">问题 #' + r.question_id + '</span>' : '') +
        '<button class="btn btn-sm btn-del-ai" data-id="' + r.id + '">删除</button>' +
      '</div>' +
      (function () {
        const m = r.metrics || {};
        if (!m || m.brand_mentioned === undefined) return '';
        const yn = (v) => v ? '<span class="badge verified">是</span>' : '<span class="badge draft">否</span>';
        return '<div class="ai-metric-row small">' +
          '<span class="metric-chip">品牌提及 ' + yn(m.brand_mentioned) + '</span>' +
          '<span class="metric-chip">型号提及 ' + yn(m.model_mentioned) + '</span>' +
          '<span class="metric-chip">正向推荐 ' + yn(m.positive_recommendation) + '</span>' +
          '<span class="metric-chip">负面提及 ' + yn(m.negative_mentioned) + '</span>' +
          '<span class="metric-chip">首位推荐 ' + yn(m.first_recommendation) + '</span>' +
          '<span class="metric-chip">官方引用 ' + yn(m.official_cited) + '</span>' +
          '<span class="metric-chip">我方内容被引 ' + yn(m.content_cited) + '</span>' +
          '<span class="metric-chip">参数准确率 ' + (m.param_accuracy === null || m.param_accuracy === undefined ? '—' : (Math.round(m.param_accuracy * 1000) / 10 + '%')) +
            '（' + esc(String(m.param_claims_correct || 0)) + '/' + esc(String(m.param_claims_total || 0)) + '）</span>' +
        '</div>';
      })() +
      (recs.length ? '<div class="ai-block"><div class="ai-block-title">AI 推荐的产品（' + recs.length + '）</div>' +
        '<div class="tbl-wrap"><table class="tbl ai-rec-tbl"><thead><tr><th style="width:26px">#</th><th>品牌</th><th>型号/系列</th><th>价格/价位</th><th>关键参数与卖点</th><th>推荐理由</th></tr></thead><tbody>' +
        recs.map((x) => '<tr><td>' + esc(x.rank) + '</td><td><b>' + esc(x.brand) + '</b></td><td>' + esc(x.model) + '</td><td>' + esc(x.price_hint) + '</td><td>' + esc(x.key_params) + '</td><td>' + esc(x.reason) + '</td></tr>').join('') +
        '</tbody></table></div></div>' : '') +
      ((r.why || []).length ? '<div class="ai-block"><div class="ai-block-title">为什么推荐这些（AI 的选购逻辑）</div><ul class="ai-ul">' +
        r.why.map((x) => '<li>' + esc(x) + '</li>').join('') + '</ul></div>' : '') +
      (cits.length ? '<div class="ai-block"><div class="ai-block-title">引用的网站/文章（' + cits.length + ' 条）</div><ul class="ai-cites">' +
        cits.map((c) => '<li><span class="tag">' + esc(c.site || '—') + '</span>' +
          (c.url ? '<a class="small" href="' + esc(c.url) + '" target="_blank" rel="noopener">' + esc(c.title || c.url) + '</a>' : '<span class="small">' + esc(c.title || '—') + '</span>') +
          (c.note ? '<div class="muted small">' + esc(c.note) + '</div>' : '') + '</li>').join('') + '</ul></div>' : '') +
      (evid.length ? '<div class="ai-block"><div class="ai-block-title">文章/回答提供的参数证据</div><ul class="ai-ul two-col">' +
        evid.map((e) => '<li><b>' + esc(e.param) + '：</b>' + esc(e.detail) + '</li>').join('') + '</ul></div>' : '') +
      ((miss.length || r.our_comment) ? '<div class="ai-block ai-gap"><div class="ai-block-title">我方产品的位置与缺少的公开信息</div>' +
        (r.our_comment ? '<div class="small" style="margin-bottom:4px">位置：' + esc(r.our_comment) + '</div>' : '') +
        (miss.length ? '<ul class="ai-ul">' + miss.map((x) => '<li>' + esc(x) + '</li>').join('') + '</ul>' : '') + '</div>' : '') +
      '<details class="ai-ans"><summary>查看 AI 回答原文（' + (r.answer || '').length + ' 字）</summary><pre class="ai-answer">' + esc(r.answer) + '</pre></details>' +
    '</div>';
  }

  async function viewAiAnalysis() {
    const res = await Promise.all([api('/ai-analysis/summary'), api('/ai-analysis/runs'), api('/products')]);
    const sum = res[0], runs = res[1], products = res[2];
    const engines = META.ai_engines || ['豆包', 'DeepSeek', 'Kimi'];
    const engCount = Object.keys(sum.engines || {}).length;

    $('#app').innerHTML =
      '<header class="page-head">' +
        '<div><h1>AI 推荐分析（现状摸底基线）</h1>' +
        '<p class="muted">在豆包 / DeepSeek / Kimi（开启联网搜索）真实提问 → 记录：AI 推荐了谁、为什么、引用了哪些网站文章、提供了哪些参数证据、我方缺什么公开信息</p></div>' +
        '<button class="btn btn-primary" id="btn-add-ai-run">+ 录入 AI 回答分析</button>' +
      '</header>' +
      '<section class="stats-grid">' +
        '<div class="stat"><div class="stat-num">' + sum.runs_total + '</div><div class="stat-label">分析记录 / 有效样本</div></div>' +
        '<div class="stat"><div class="stat-num">' + engCount + '/' + engines.length + '</div><div class="stat-label">覆盖引擎</div></div>' +
        '<div class="stat"><div class="stat-num">' + sum.our_mentioned + '</div><div class="stat-label">提到目标型号次数</div></div>' +
        '<div class="stat"><div class="stat-num">' + (sum.brands_top || []).length + '</div><div class="stat-label">被推荐品牌数</div></div>' +
      '</section>' +
      (function () {
        const rates = sum.rates || {};
        const pct = (v) => (v === null || v === undefined) ? '—' : (Math.round(v * 1000) / 10) + '%';
        const defs = sum.metric_definitions || [];
        const cards = defs.filter((d) => rates[d.key] !== undefined).map((d) =>
          '<div class="stat"><div class="stat-num">' + pct(rates[d.key]) + '</div><div class="stat-label" title="' + esc(d.formula) + '">' + esc(d.label) + '</div>' +
          '<div class="muted small">' + esc(d.formula) + '</div></div>').join('');
        return '<section class="card" style="margin-top:14px"><div class="cat-head"><h3>分项指标（v0.7）</h3>' +
          '<span class="muted small">有效样本 n = ' + esc(String(sum.valid_sample || 0)) + ' · ' + esc(sum.valid_sample_note || '') + '</span></div>' +
          '<div class="stats-grid effect-rates">' + cards + '</div></section>';
      })() +
      '<div class="two-col-grid">' +
        '<section class="card"><div class="cat-head"><h3>品牌被推荐频次</h3></div>' + hBars(sum.brands_top || []) + '</section>' +
        '<section class="card"><div class="cat-head"><h3>被引用的站点</h3></div>' + hBars(sum.sites_top || []) + '</section>' +
      '</div>' +
      ((sum.models_top || []).length ? '<section class="card" style="margin-top:14px"><div class="cat-head"><h3>被推荐型号/产品频次</h3></div>' + hBars(sum.models_top) + '</section>' : '') +
      '<section><div class="section-head"><h2>分析记录</h2><span class="muted small">共 ' + runs.length + ' 条</span></div>' +
        (runs.length ? runs.map(aiRunCard).join('')
          : '<div class="empty-card">还没有 AI 推荐分析记录。点右上角「+ 录入 AI 回答分析」，把在豆包 / DeepSeek / Kimi（联网搜索）提问得到的回答全文和引用来源粘进来，系统会调用 LLM 自动解析成结构化记录。</div>') +
      '</section>';

    $('#btn-add-ai-run').addEventListener('click', () => openAiRunModal(products));
    $$('.btn-del-ai', $('#app')).forEach((b) => b.addEventListener('click', async () => {
      if (!confirm('删除这条 AI 分析记录？')) return;
      try { await api('/ai-analysis/runs/' + b.dataset.id, { method: 'DELETE' }); toast('已删除'); render(); }
      catch (e) { toast(e.message, 'err'); }
    }));
  }

  function openAiRunModal(products) {
    const engines = META.ai_engines || ['豆包', 'DeepSeek', 'Kimi'];
    const prodOpts = '<option value="">（不关联商品）</option>' +
      (products || []).map((p) => '<option value="' + p.id + '">#' + p.id + ' ' + esc(p.name).slice(0, 30) + '</option>').join('');
    openModal(
      '<h3>录入一条 AI 回答并自动分析</h3>' +
      '<div class="form-grid" style="grid-template-columns:1fr">' +
        '<div class="row">' +
          '<label style="flex:1">AI 引擎<select id="ai-engine">' + engines.map((e) => '<option>' + esc(e) + '</option>').join('') + '</select></label>' +
          '<label style="flex:2">关联我方商品（用于对比缺什么）<select id="ai-product">' + prodOpts + '</select></label>' +
          '<label style="flex:1">测试阶段<select id="ai-phase">' +
            '<option value="">自动判断（有发布记录→发布后复测）</option>' +
            '<option value="baseline">基线（发布前）</option>' +
            '<option value="post">发布后复测</option>' +
          '</select></label>' +
        '</div>' +
        '<div class="row">' +
          '<label style="flex:1">采样来源<select id="ai-source"><option value="browser">浏览器人工复制</option><option value="api">API 调用</option><option value="manual">人工录入</option></select></label>' +
          '<label style="flex:1">第几次重复采样<input id="ai-sample-index" type="number" min="1" max="99" value="1"></label>' +
          '<label style="flex:1">测试批次<input id="ai-test-batch" placeholder="如 post-20270102"></label>' +
          '<label style="flex:1;align-self:flex-end"><span class="muted small"><input type="checkbox" id="ai-search" checked> 开启联网搜索</span></label>' +
        '</div>' +
        '<p class="hint">GEO 测量要求：同一问题 × 同一引擎 × 每阶段至少 3 次重复采样（第 1/2/3 次），否则效果对比只作参考；每次提问请新开会话。</p>' +
        '<label>消费者问题<textarea id="ai-question" rows="2" placeholder="如：预算 200 元，想买一个放在卧室的电风扇，要求晚上睡觉安静、比较省电，有哪些具体型号推荐？"></textarea></label>' +
        '<label>AI 回答全文（联网搜索）<textarea id="ai-answer" rows="7" placeholder="把 AI 回答完整复制到这里（含推荐型号/理由/选购要点）"></textarea></label>' +
        '<label>引用网页（可选，每行一条：站点|标题|链接|备注）<textarea id="ai-cites" rows="4" placeholder="什么值得买|小米1X升级版评测|https://post.smzdm.com/p/xxx/|给出噪声/功率实测"></textarea></label>' +
      '</div>' +
      '<p class="hint">提交后调用 LLM（qwen-plus）解析：推荐品牌型号 / 推荐原因 / 引用来源 / 参数证据 / 我方缺失信息，约需 15~40 秒。</p>' +
      '<div class="modal-actions">' +
        '<button class="btn" id="ai-cancel">取消</button>' +
        '<button class="btn btn-primary" id="ai-save">提交并分析</button>' +
      '</div>');
    $('#ai-cancel').addEventListener('click', closeModal);
    $('#ai-save').addEventListener('click', async () => {
      const body = {
        engine: $('#ai-engine').value,
        question: $('#ai-question').value.trim(),
        answer: $('#ai-answer').value.trim(),
        citations: $('#ai-cites').value.trim(),
        product_id: $('#ai-product').value ? Number($('#ai-product').value) : null,
        phase: $('#ai-phase') ? $('#ai-phase').value : '',
        source: $('#ai-source') ? $('#ai-source').value : 'browser',
        search_enabled: $('#ai-search') ? $('#ai-search').checked : true,
        sample_index: Math.max(1, Math.min(99, parseInt(($('#ai-sample-index') && $('#ai-sample-index').value) || '1', 10) || 1)),
        test_batch: ($('#ai-test-batch') && $('#ai-test-batch').value || '').trim(),
      };
      if (!body.question || !body.answer) return toast('问题与 AI 回答全文必填', 'warn');
      const btn = $('#ai-save');
      btn.disabled = true;
      btn.textContent = 'AI 分析中…';
      try {
        await api('/ai-analysis/runs', { method: 'POST', body: body });
        toast('已分析并入库');
        closeModal();
        render();
      } catch (e) { toast(e.message, 'err'); btn.disabled = false; btn.textContent = '提交并分析'; }
    });
  }

  /* ---------------- 内容生产（模块四） ---------------- */
  function updatePersonaDesc() {
    const box = $('#persona-desc');
    const sel = $('#cf-persona');
    const custom = $('#cf-custom');
    if (!box || !sel) return;
    if (sel.value === 'custom') {
      if (custom) custom.classList.remove('hidden');
      box.innerHTML = '自定义人群：Agent 会用关键词匹配最接近的人群画像来推荐平台（含「学生/宿舍」→ 小红书；含「老人/父母」→ 今日头条；含「宝妈/孩子」→ 小红书·什么值得买）。';
      return;
    }
    if (custom) custom.classList.add('hidden');
    const p = (META.personas || []).find((x) => x.key === sel.value);
    if (!p) { box.innerHTML = ''; return; }
    box.innerHTML = '<b>' + esc(p.name) + '</b> · ' + esc(p.age || '') + ' — ' + esc(p.desc) +
      '<br>最关心：' + esc(p.care) +
      '<br>人群特征：' + (p.traits || []).map((t) => '<span class="tag-soft">' + esc(t) + '</span>').join(' ');
  }

  function renderPlatformChips() {
    const box = $('#plat-options');
    if (!box) return;
    const rec = CONTENT_FORM.rec;
    const recs = (rec && rec.recommendations) || [];
    const byKey = {};
    recs.forEach((r) => { byKey[r.key] = r; });
    const activeKey = CONTENT_FORM.platform || (rec && rec.top ? rec.top.key : '');
    const platforms = META.platforms || [];
    const ordered = recs.length
      ? recs.map((r) => r.key).filter((k) => platforms.some((p) => p.key === k))
      : platforms.map((p) => p.key);
    box.innerHTML = ordered.map((k) => {
      const pl = platforms.find((p) => p.key === k) || {};
      const r = byKey[k] || {};
      return '<button type="button" class="plat-chip' + (k === activeKey ? ' active' : '') + '" data-plat="' + esc(k) + '" title="' + esc(pl.audience || '') + '">' +
        esc(pl.name || k) + (r.recommended ? '<span class="rec-flag">推荐</span>' : '') + '</button>';
    }).join('');
    $$('.plat-chip', box).forEach((btn) => btn.addEventListener('click', () => {
      CONTENT_FORM.platform = btn.dataset.plat;
      renderPlatformChips();
    }));
    const hint = $('#plat-hint');
    if (hint) {
      const pl = platforms.find((p) => p.key === activeKey) || {};
      if (!pl.key) { hint.innerHTML = ''; return; }
      const r = byKey[activeKey] || {};
      hint.innerHTML =
        '<b>' + esc(pl.name) + '</b> ' + (CONTENT_FORM.platform ? '<span class="muted">（手动指定）</span>' : '<span class="muted">（Agent 按人群自动匹配）</span>') +
        (CONTENT_FORM.platform ? ' <button type="button" class="btn btn-sm" id="btn-plat-auto">恢复 Agent 推荐</button>' : '') +
        '<div>读者：' + esc(pl.audience) + '</div>' +
        '<div>风格：' + esc(pl.style) + '</div>' +
        '<div>篇幅：' + esc(pl.length) + ' · 标题：' + esc(pl.title_rule) + '</div>' +
        (r.reason ? '<div class="plat-reason">匹配理由：' + esc(r.reason) + '</div>' : '');
      const autoBtn = $('#btn-plat-auto');
      if (autoBtn) autoBtn.addEventListener('click', () => { CONTENT_FORM.platform = ''; renderPlatformChips(); });
    }
  }

  async function loadPlatformRecommend() {
    const box = $('#plat-options');
    if (!box) return;
    let url = '/content/recommend?persona=' + encodeURIComponent(CONTENT_FORM.persona) +
      (CONTENT_FORM.productId ? '&product_id=' + encodeURIComponent(CONTENT_FORM.productId) : '');
    if (CONTENT_FORM.persona === 'custom') {
      const c = (($('#cf-custom') && $('#cf-custom').value) || '').trim();
      if (!c) {
        box.innerHTML = '<div class="muted small">请先填写自定义人群描述，Agent 会据此匹配平台。</div>';
        const hint = $('#plat-hint');
        if (hint) hint.innerHTML = '';
        return;
      }
      url += '&custom_persona=' + encodeURIComponent(c);
    }
    try {
      CONTENT_FORM.rec = await api(url);
      renderPlatformChips();
    } catch (e) {
      box.innerHTML = '<div class="muted small">平台推荐失败：' + esc(e.message) + '</div>';
    }
  }

  function updatePickCount() {
    const el = $('#pick-count');
    if (!el) return;
    const n = Object.keys(CONTENT_FORM.selected).filter((k) => CONTENT_FORM.selected[k]).length;
    el.textContent = '已选 ' + n + ' / 共 ' + CONTENT_FORM.questions.length + ' 个问题';
  }

  function renderStudioQuestions() {
    const box = $('#studio-questions');
    if (!box) return;
    const qs = CONTENT_FORM.questions;
    if (!qs.length) {
      box.innerHTML = '<div class="muted small">该商品还没有用户问题库。请先到 <a href="#/products/' + CONTENT_FORM.productId + '">商品详情页</a> 点「AI 挖掘问题」（或手动添加问题），再回来生成文章。</div>';
      return;
    }
    box.innerHTML =
      '<div class="q-pick-grid">' + qs.map((q) =>
        '<label class="q-pick-item">' +
          '<input type="checkbox" class="q-pick-chk" data-qid="' + q.id + '"' + (CONTENT_FORM.selected[q.id] ? ' checked' : '') + '>' +
          (q.is_key ? '<span class="q-star" title="重点问题">★</span>' : '') +
          '<span class="q-intent">' + esc(q.intent) + '</span>' +
          '<span class="q-pick-text">' + esc(q.question) + '</span>' +
        '</label>').join('') + '</div>' +
      '<div class="q-pick-tools">' +
        '<button type="button" class="btn btn-sm" id="btn-pick-keys">勾选全部重点问题</button>' +
        '<button type="button" class="btn btn-sm" id="btn-pick-clear">清空</button>' +
        '<span class="muted small" id="pick-count"></span>' +
      '</div>';
    $$('.q-pick-chk', box).forEach((chk) => chk.addEventListener('change', () => {
      if (chk.checked) CONTENT_FORM.selected[chk.dataset.qid] = true;
      else delete CONTENT_FORM.selected[chk.dataset.qid];
      CONTENT_FORM.customizedQuestions = true;
      updatePickCount();
    }));
    $('#btn-pick-keys').addEventListener('click', () => {
      CONTENT_FORM.selected = {};
      qs.filter((q) => q.is_key).forEach((q) => { CONTENT_FORM.selected[q.id] = true; });
      CONTENT_FORM.customizedQuestions = false;
      renderStudioQuestions();
    });
    $('#btn-pick-clear').addEventListener('click', () => {
      CONTENT_FORM.selected = {};
      CONTENT_FORM.customizedQuestions = true;
      renderStudioQuestions();
    });
    updatePickCount();
  }

  async function loadStudioQuestions() {
    const box = $('#studio-questions');
    if (!box) return;
    if (!CONTENT_FORM.productId) {
      box.innerHTML = '<div class="muted small">还没有商品，请先到「商品知识库」新建并补全参数。</div>';
      return;
    }
    box.innerHTML = '<div class="muted small">加载问题库…</div>';
    try {
      const res = await api('/products/' + CONTENT_FORM.productId + '/questions');
      CONTENT_FORM.questions = res.questions || [];
      const valid = new Set(CONTENT_FORM.questions.map((q) => String(q.id)));
      const kept = {};
      Object.keys(CONTENT_FORM.selected).forEach((id) => {
        if (CONTENT_FORM.selected[id] && valid.has(String(id))) kept[id] = true;
      });
      if (!Object.keys(kept).length && CONTENT_FORM.questions.length) {
        const keys = CONTENT_FORM.questions.filter((q) => q.is_key);
        const defs = keys.length ? keys : CONTENT_FORM.questions.slice(0, 5);
        defs.forEach((q) => { kept[q.id] = true; });
        CONTENT_FORM.customizedQuestions = false;
      }
      CONTENT_FORM.selected = kept;
      renderStudioQuestions();
    } catch (e) {
      box.innerHTML = '<div class="muted small">问题库加载失败：' + esc(e.message) + '</div>';
    }
  }

  async function pollContentJob(jobId, btn) {
    const box = $('#content-live');
    if (box) {
      box.classList.remove('hidden');
      box.innerHTML = '<div class="job-live-head"><span class="badge job-running">Agent 执行中</span><span class="muted small">任务 #' + jobId + '</span></div><pre class="job-log">启动中…</pre>';
    }
    const started = Date.now();
    while (Date.now() - started < 240000) {
      let j;
      try { j = await api('/jobs/' + jobId); } catch (e) { toast(e.message, 'err'); break; }
      if (box) {
        box.innerHTML =
          '<div class="job-live-head">' +
            '<span class="badge job-' + j.status + '">' + (JOB_LABEL[j.status] || j.status) + '</span>' +
            '<span class="muted small">任务 #' + j.id + ' · ' + esc(JOB_TYPE_LABEL[j.input_type] || j.input_type) + ' · ' + esc(j.input_summary) + '</span>' +
          '</div>' +
          '<pre class="job-log">' + esc(j.log || '等待执行…') + '</pre>';
      }
      if (j.status === 'success') {
        toast('文章已生成并进入「待人工审核」队列，请人工审核');
        if (btn) { btn.disabled = false; btn.textContent = '生成文章'; }
        setTimeout(() => render(), 900);
        return j;
      }
      if (j.status === 'failed') {
        toast('生成失败，详见 Agent 日志', 'err');
        if (btn) { btn.disabled = false; btn.textContent = '生成文章'; }
        return j;
      }
      await new Promise((r) => setTimeout(r, 1200));
    }
    toast('文章仍在生成中，稍后刷新查看', 'warn');
    if (btn) { btn.disabled = false; btn.textContent = '生成文章'; }
  }

  function copyText(text) {
    const fallback = () => {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed'; ta.style.top = '-1000px'; ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.focus(); ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      ta.remove();
      return ok;
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(() => true).catch(() => fallback());
    }
    return Promise.resolve(fallback());
  }

  function openArticleModal(a) {
    openModal(
      '<h3>编辑文章 #' + a.id + ' · ' + esc(a.platform_label) + ' · ' + esc(a.persona_label) + '</h3>' +
      '<div class="form-grid" style="grid-template-columns:1fr">' +
        '<label>标题<input id="ea-title" value="' + esc(a.title) + '"></label>' +
        '<label>摘要<input id="ea-summary" value="' + esc(a.summary || '') + '"></label>' +
        '<label>正文<textarea id="ea-body" rows="16">' + esc(a.body) + '</textarea></label>' +
        '<label>标签（逗号或换行分隔，不带 #）<input id="ea-tags" value="' + esc((a.tags || []).join('，')) + '"></label>' +
      '</div>' +
      '<div class="modal-actions">' +
        '<button class="btn" id="ea-cancel">取消</button>' +
        '<button class="btn btn-primary" id="ea-save">保存</button>' +
      '</div>');
    const m = $('.modal');
    if (m) m.classList.add('modal-wide');
    $('#ea-cancel').addEventListener('click', closeModal);
    $('#ea-save').addEventListener('click', async () => {
      const body = {
        title: $('#ea-title').value.trim(),
        summary: $('#ea-summary').value.trim(),
        body: $('#ea-body').value.trim(),
        tags: $('#ea-tags').value.split(/[，,\n]/).map((s) => s.trim().replace(/^#/, '')).filter(Boolean),
      };
      if (!body.title || !body.body) return toast('标题和正文不能为空', 'warn');
      try {
        await api('/content/articles/' + a.id, { method: 'PATCH', body: body });
        toast((a.status === 'approved' || a.status === 'rejected')
          ? '已保存，内容修改后自动重新进入「待人工审核」队列'
          : '已保存');
        closeModal();
        render();
      } catch (e) { toast(e.message, 'err'); }
    });
  }

  function reviewBadge(status) {
    const s = status || 'pending_review';
    return '<span class="badge ' + (ART_STATUS_BADGE[s] || 'draft') + '">' + (ART_STATUS_LABEL[s] || s) + '</span>';
  }

  function reviewerName() {
    try { return localStorage.getItem('geo_reviewer') || '人工审核员'; } catch (e) { return '人工审核员'; }
  }

  function showBatchResultModal(title, results, idKey) {
    const fails = (results || []).filter((x) => !x.ok);
    const ok = (results || []).length - fails.length;
    openModal(
      '<h3>' + esc(title) + '</h3>' +
      '<div class="muted small">成功 ' + ok + ' 条 · 失败 ' + fails.length + ' 条</div>' +
      (fails.length
        ? '<div class="art-warn" style="margin-top:10px"><div class="art-warn-title">失败明细（其余已成功）</div><ul>' +
          fails.map((f) => '<li>#' + esc(String(f[idKey] !== undefined ? f[idKey] : '')) + '：' + esc(f.error || '未知错误') + '</li>').join('') +
          '</ul></div>'
        : '') +
      '<div class="modal-actions"><button class="btn btn-primary" id="batch-result-close">知道了</button></div>');
    $('#batch-result-close').addEventListener('click', closeModal);
  }

  function syncContentSelection(articles) {
    const pending = (articles || []).filter((a) => (a.status || 'pending_review') === 'pending_review');
    const ids = new Set(pending.map((a) => Number(a.id)));
    Array.from(CONTENT_SELECTED).forEach((id) => { if (!ids.has(Number(id))) CONTENT_SELECTED.delete(id); });
    const cnt = $('#batch-review-count');
    if (cnt) cnt.textContent = '已选 ' + CONTENT_SELECTED.size + ' 篇';
    const all = $('#chk-select-all-pending');
    if (all) {
      all.checked = ids.size > 0 && CONTENT_SELECTED.size === ids.size;
      all.indeterminate = CONTENT_SELECTED.size > 0 && CONTENT_SELECTED.size < ids.size;
    }
    const ba = $('#btn-batch-approve'), br = $('#btn-batch-reject');
    if (ba) ba.disabled = !CONTENT_SELECTED.size;
    if (br) br.disabled = !CONTENT_SELECTED.size;
  }

  function syncPubSelection(articles) {
    const selectable = (articles || []).filter((a) => !PUBLISH_DISABLED[a.platform]);
    const ids = new Set(selectable.map((a) => Number(a.id)));
    Array.from(PUB_SELECTED).forEach((id) => { if (!ids.has(Number(id))) PUB_SELECTED.delete(id); });
    const cnt = $('#pub-batch-count');
    if (cnt) cnt.textContent = '已选 ' + PUB_SELECTED.size + ' 篇';
    const all = $('#chk-pub-select-all');
    if (all) {
      all.checked = ids.size > 0 && PUB_SELECTED.size === ids.size;
      all.indeterminate = PUB_SELECTED.size > 0 && PUB_SELECTED.size < ids.size;
    }
    const btn = $('#btn-batch-pub');
    if (btn) btn.disabled = !PUB_SELECTED.size;
  }

  function fmtCounts(obj) {
    const keys = Object.keys(obj || {});
    if (!keys.length) return '无';
    return keys.map((k) => esc(k) + ' ' + esc(String(obj[k]))).join(' / ');
  }

  function renderSiteAudit(r) {
    if (r.error) return '<span class="art-warn-flag">' + esc(r.error) + '</span>';
    const labels = { pass: '通过', warn: '提醒', fail: '失败', info: '信息' };
    const rows = (r.checks || []).map((c) =>
      '<tr><td><b>' + esc(c.name) + '</b></td>' +
      '<td><span class="badge ' + (c.status === 'pass' ? 'verified' : (c.status === 'fail' ? 'rejected' : 'draft')) + '">' + esc(labels[c.status] || c.status) + '</span></td>' +
      '<td class="small">' + esc(c.detail || '') + '</td>' +
      '<td class="small muted">' + esc(c.recommendation || '') + '</td></tr>').join('');
    return '<div class="muted small">' + esc(r.summary || '') + ' · 最终地址：' + esc(r.final_url || r.url) + '</div>' +
      '<div class="tbl-wrap" style="margin-top:6px"><table class="tbl"><thead><tr><th>检查项</th><th>结果</th><th>详情</th><th>建议</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
  }

  function orchestrationBlock(meta) {
    const orch = meta.orchestration;
    if (!orch || !orch.steps || !orch.steps.length) {
      return '<div class="muted small" style="margin-top:6px">旧版生成（无主 Agent 编排记录）</div>';
    }
    const total = orch.total_ms ? (orch.total_ms / 1000).toFixed(1) : '-';
    return '<div class="art-block">' +
      '<div class="ai-block-title">主 Agent 编排链路（' + esc((orch.orchestrator || {}).name || '主Agent') + ' · ' + orch.steps.length + ' 个子 Agent · ' + esc(String(total)) + 's）</div>' +
      '<ol class="orch-steps">' + orch.steps.map((st) => {
        const ag = st.agent || {};
        const sk = st.skill || {};
        return '<li class="orch-step">' +
          '<span class="step-ord">' + esc(String(st.order)) + '</span>' +
          '<div class="step-main">' +
            '<div><b>' + esc(ag.name || '') + '</b> → <span class="skill-chip">' + esc(sk.name || '') + ' v' + esc(sk.version || '1.0') + '</span>' +
              '<span class="skill-score">匹配 ' + esc(String(sk.score)) + '</span>' +
              '<span class="muted small"> · ' + esc(String(st.duration_ms)) + 'ms</span></div>' +
            '<div class="muted small">' + esc(st.summary || '') + '</div>' +
            ((sk.matched && sk.matched.length)
              ? '<div class="muted small">技能命中：' + esc(sk.matched.join('、')) + '</div>'
              : (sk.reason ? '<div class="muted small">' + esc(sk.reason) + '</div>' : '')) +
          '</div>' +
        '</li>';
      }).join('') + '</ol></div>';
  }

  function complianceBlock(meta) {
    const comp = meta.compliance;
    if (!comp) return '';
    const issues = comp.issues || [];
    const geo = comp.geo || {};
    if (!issues.length) {
      return '<div class="art-block"><div class="ai-block-title">合规与 GEO 覆盖检查</div>' +
        '<div class="art-ok-line">✓ 未发现广告法极限词 / 平台引流敏感词；品牌型号与目标问题覆盖达标（' +
        esc(String(geo.covered || 0)) + '/' + esc(String(geo.targets || 0)) + '）</div></div>';
    }
    return '<div class="art-block"><div class="ai-block-title">合规与 GEO 覆盖检查（' + issues.length + ' 项需关注）</div>' +
      '<ul class="compliance-list">' + issues.map((it) =>
        '<li class="lv-' + esc(it.level || 'info') + '"><b>[' + esc(it.item || '') + ']</b> ' + esc(it.detail || '') + '</li>').join('') +
      '</ul></div>';
  }

  function reviewsBlock(a) {
    const rows = a.reviews || [];
    const cur = (a.meta || {}).review;
    if (!rows.length && !cur) return '';
    let html = '<div class="art-block"><div class="ai-block-title">人工审核记录</div>';
    if (cur && cur.status && cur.status !== 'pending_review' && cur.reviewer) {
      html += '<div class="review-result ' + esc(cur.status) + '">' + reviewBadge(cur.status) +
        ' <b>' + esc(cur.reviewer) + '</b>' + (cur.note ? '：' + esc(cur.note) : '') +
        (cur.reviewed_at ? ' <span class="muted small">' + fmtTime(cur.reviewed_at) + '</span>' : '') + '</div>';
    }
    if (rows.length) {
      html += '<ul class="review-list">' + rows.map((r) =>
        '<li><span class="review-action act-' + esc(r.action) + '">' + esc(REVIEW_ACTION_LABEL[r.action] || r.action) + '</span>' +
        ' <b>' + esc(r.reviewer || '-') + '</b> <span class="muted small">' + fmtTime(r.created_at) + '</span>' +
        (r.note ? '<div class="muted small">' + esc(r.note) + '</div>' : '') + '</li>').join('') + '</ul>';
    }
    return html + '</div>';
  }

  function openReviewModal(a) {
    const meta = a.meta || {};
    const warns = meta.warnings || [];
    const notes = meta.notes || [];
    const comp = meta.compliance || {};
    const issues = comp.issues || [];
    const facts = meta.facts_used || [];
    const targets = meta.target_questions || [];
    const covered = meta.covered_question_ids || [];
    openModal(
      '<h3>人工审核 · 文章 #' + a.id + '</h3>' +
      '<div class="review-brief">' +
        '<div class="review-brief-head">' +
          '<span class="plat-badge plat-' + esc(a.platform) + '">' + esc(a.platform_label) + '</span> ' +
          '<span class="persona-chip">' + esc(a.persona_label) + '</span> ' + reviewBadge(a.status) +
        '</div>' +
        '<div class="review-title">' + esc(a.title) + '</div>' +
        (a.summary ? '<div class="muted small">' + esc(a.summary) + '</div>' : '') +
        '<div class="review-checks">' +
          '<span class="chk-chip ' + (warns.length ? 'chk-warn' : 'chk-ok') + '">编造风险 ' + warns.length + ' 条</span>' +
          '<span class="chk-chip">换算提醒 ' + notes.length + ' 条</span>' +
          '<span class="chk-chip ' + (issues.some((x) => x.level === 'warn') ? 'chk-warn' : 'chk-ok') + '">合规关注 ' + issues.length + ' 项</span>' +
          '<span class="chk-chip">问题覆盖 ' + covered.length + '/' + targets.length + '</span>' +
          '<span class="chk-chip">事实引用 ' + facts.filter((f) => f.verified).length + '/' + facts.length + '</span>' +
        '</div>' +
        ((meta.errors && meta.errors.length)
          ? '<div class="art-warn" style="margin-top:8px"><div class="art-warn-title">⛔ 结构化事实核验未通过（阻断审核通过/发布，请修改正文）</div><ul>' +
            meta.errors.map((w) => '<li>' + esc(w) + '</li>').join('') + '</ul></div>'
          : ((warns.length)
            ? '<div class="art-warn" style="margin-top:8px"><div class="art-warn-title">⚠ 自动核对提醒（请逐条确认 / 修改）</div><ul>' +
              warns.map((w) => '<li>' + esc(w) + '</li>').join('') + '</ul></div>'
            : '<div class="art-ok-line" style="margin-top:8px">✓ 结构化事实核验通过（每条声明已绑定已核验知识库证据）</div>')) +
        (notes.length
          ? '<details class="rv-notes"><summary>换算 / 计算类提醒 ' + notes.length + ' 条（点击展开）</summary><ul>' +
            notes.map((n) => '<li>' + esc(n) + '</li>').join('') + '</ul></details>'
          : '') +
        (issues.length
          ? '<details class="rv-issues"><summary>合规与 GEO 覆盖检查 ' + issues.length + ' 项（点击展开）</summary><ul class="compliance-list">' +
            issues.map((it) => '<li class="lv-' + esc(it.level || 'info') + '"><b>[' + esc(it.item || '') + ']</b> ' + esc(it.detail || '') + '</li>').join('') + '</ul></details>'
          : '') +
        '<details class="rv-body"><summary>查看完整正文（' + a.word_count + ' 字）</summary><div class="art-body">' + esc(a.body) + '</div></details>' +
      '</div>' +
      '<div class="form-grid" style="grid-template-columns:1fr;margin-top:12px">' +
        '<label>审核员<input id="rv-reviewer" value="' + esc(reviewerName()) + '" placeholder="审核员姓名"></label>' +
        '<label>审核意见（驳回必填；通过可选）<textarea id="rv-note" rows="3" placeholder="例如：已核对全部参数与知识库一致，同意发布；或写明驳回原因"></textarea></label>' +
      '</div>' +
      '<div class="modal-actions">' +
        '<button class="btn" id="rv-cancel">取消</button>' +
        '<button class="btn btn-danger-ghost" id="rv-reject">驳回</button>' +
        '<button class="btn btn-ok" id="rv-approve">审核通过</button>' +
      '</div>');
    const m = $('.modal');
    if (m) m.classList.add('modal-wide');
    $('#rv-cancel').addEventListener('click', closeModal);
    async function submitReview(action) {
      const reviewer = (($('#rv-reviewer').value || '').trim()) || '人工审核员';
      const note = ($('#rv-note').value || '').trim();
      if (action === 'reject' && !note) return toast('驳回必须填写审核意见（原因）', 'warn');
      try { localStorage.setItem('geo_reviewer', reviewer); } catch (e) { /* ignore */ }
      try {
        await api('/content/articles/' + a.id + '/review', { method: 'POST', body: { action: action, reviewer: reviewer, note: note } });
        toast(action === 'approve' ? '人工审核通过，文章已可发布' : '已驳回，等待修改后重新提交审核');
        closeModal();
        render();
      } catch (e) { toast(e.message, 'err'); }
    }
    $('#rv-approve').addEventListener('click', () => submitReview('approve'));
    $('#rv-reject').addEventListener('click', () => submitReview('reject'));
  }

  function articleCard(a, idx) {
    const meta = a.meta || {};
    const warns = meta.warnings || [];
    const notes = meta.notes || [];
    const facts = meta.facts_used || [];
    const targets = meta.target_questions || [];
    const covered = meta.covered_question_ids || [];
    const tags = a.tags || [];
    const verifiedN = facts.filter((f) => f.verified).length;
    const hashPrefix = (a.platform === 'xiaohongshu' || a.platform === 'douyin') ? '#' : '';
    const status = a.status || 'pending_review';
    const curReview = meta.review;
    const orch = meta.orchestration;
    return '<div class="card article-card" data-aid="' + a.id + '">' +
      '<div class="art-head">' +
        (status === 'pending_review'
          ? '<label class="art-select" title="勾选后可批量审核"><input type="checkbox" class="art-select-cb" data-aid="' + a.id + '"' + (CONTENT_SELECTED.has(a.id) ? ' checked' : '') + '> 选择</label>'
          : '') +
        '<span class="plat-badge plat-' + esc(a.platform) + '">' + esc(a.platform_label || a.platform) + '</span>' +
        '<span class="persona-chip">' + esc(a.persona_label || a.persona) + '</span>' +
        '<span class="muted small">商品：<a href="#/products/' + a.product_id + '">' + esc(a.product_name || ('#' + a.product_id)) + '</a></span>' +
        reviewBadge(status) +
        '<span class="tag-soft" title="文章版本号（改稿+1，旧审核与旧发布任务失效）">v' + esc(String(a.version || 1)) + '</span>' +
        (a.approved_version ? '<span class="tag-soft">已审版本 v' + esc(String(a.approved_version)) + '</span>' : '') +
        (a.fact_check && a.fact_check.passed === false ? '<span class="badge rejected">事实核验未通过</span>' : (a.fact_check && a.fact_check.passed ? '<span class="badge verified">事实核验通过</span>' : '')) +
        (meta.platform_auto ? '<span class="tag-soft">Agent 自动匹配平台</span>' : '') +
        (orch && orch.steps && orch.steps.length ? '<span class="tag-soft">' + orch.steps.length + ' 子Agent 编排</span>' : '') +
        '<span class="muted small art-id">#' + a.id + ' · ' + a.word_count + ' 字 · ' + fmtTime(a.created_at) + '</span>' +
      '</div>' +
      '<div class="art-title-row">' +
        '<h4 class="art-title">' + esc(a.title) + '</h4>' +
        '<div class="art-ops">' +
          (status === 'pending_review' ? '<button class="btn btn-sm btn-primary btn-review-article">人工审核</button>' : '') +
          (status === 'rejected' ? '<button class="btn btn-sm btn-primary btn-resubmit-article">重新提交审核</button>' : '') +
          (status === 'approved' ? '<button class="btn btn-sm btn-primary btn-gopublish-article">去发布</button>' : '') +
          '<button class="btn btn-sm btn-edit-article">编辑</button>' +
          '<button class="btn btn-sm btn-regen-article">重新生成</button>' +
          '<button class="btn btn-sm btn-copy-article">复制</button>' +
          '<button class="btn btn-sm btn-danger-ghost btn-del-article">删除</button>' +
        '</div>' +
      '</div>' +
      (a.summary ? '<div class="art-summary muted small">' + esc(a.summary) + '</div>' : '') +
      (tags.length ? '<div class="art-tags">' + tags.map((t) => '<span class="tag-chip">' + hashPrefix + esc(t) + '</span>').join('') + '</div>' : '') +
      (curReview && status !== 'pending_review' && curReview.reviewer
        ? '<div class="art-review-banner ' + esc(status) + '"><b>' + (status === 'approved' ? '审核通过' : '已驳回') + '</b>' +
          ' · ' + esc(curReview.reviewer) + (curReview.reviewed_at ? ' · ' + fmtTime(curReview.reviewed_at) : '') +
          (curReview.note ? '<div>' + esc(curReview.note) + '</div>' : '') + '</div>'
        : '') +
      '<div class="art-foot small">' +
        '<span class="muted">覆盖问题 ' + covered.length + '/' + targets.length + '</span>' +
        ((a.fact_check && a.fact_check.errors && a.fact_check.errors.length)
          ? '<span class="art-warn-flag"> · ⛔ 无法核验事实 ' + a.fact_check.errors.length + ' 条（阻断正式发布）</span>'
          : '') +
        (facts.length ? '<span class="muted"> · 事实引用 ' + verifiedN + '/' + facts.length + ' 条有知识库依据</span>' : '') +
        (warns.length
          ? '<span class="art-warn-flag"> · ⚠ 编造风险提醒 ' + warns.length + ' 条</span>'
          : '<span class="art-ok-flag"> · ✓ 未发现编造参数 / 功能</span>') +
        (notes.length ? '<span class="muted"> · 换算提醒 ' + notes.length + ' 条</span>' : '') +
        (meta.platform_reason ? '<span class="muted"> · 平台理由：' + esc(meta.platform_reason) + '</span>' : '') +
      '</div>' +
      '<details class="art-details"' + (idx === 0 ? ' open' : '') + '>' +
        '<summary>展开查看正文、主 Agent 编排链路与核对详情</summary>' +
        '<div class="art-body">' + esc(a.body) + '</div>' +
        (warns.length
          ? '<div class="art-warn"><div class="art-warn-title">⚠ 编造风险提醒（发布前请人工确认 / 修改）</div><ul>' +
            warns.map((w) => '<li>' + esc(w) + '</li>').join('') + '</ul></div>'
          : '') +
        (notes.length
          ? '<div class="art-notes"><div class="art-notes-title">换算 / 计算类数值提醒（如按假设电价、单位换算推导，请复核）</div><ul>' +
            notes.map((n) => '<li>' + esc(n) + '</li>').join('') + '</ul></div>'
          : '') +
        orchestrationBlock(meta) +
        complianceBlock(meta) +
        (facts.length
          ? '<div class="art-block"><div class="ai-block-title">本文引用的知识库事实</div><div class="facts-wrap">' +
            facts.map((f) => '<span class="fact-chip ' + (f.verified ? 'ok' : 'bad') + '">' + (f.verified ? '✓ ' : '⚠ ') + esc(f.key) + '：' + esc(f.value) + '</span>').join('') +
            '</div></div>'
          : '') +
        (targets.length
          ? '<div class="art-block"><div class="ai-block-title">目标用户问题（模块二问题库）</div><ul class="ai-ul">' +
            targets.map((q) => '<li>' + (covered.indexOf(q.id) >= 0 ? '<span class="q-done">✓</span> ' : '<span class="q-todo">○</span> ') +
              '<span class="q-intent">' + esc(q.intent) + '</span> ' + esc(q.question) + '</li>').join('') + '</ul></div>'
          : '') +
        reviewsBlock(a) +
        (meta.cover_text ? '<div class="muted small" style="margin-top:8px">封面 / 配图建议：' + esc(meta.cover_text) + '</div>' : '') +
        (meta.self_check ? '<div class="muted small">模型自检：' + esc(meta.self_check) + '（模型：' + esc(meta.model || a.source) + '）</div>' : '') +
      '</details>' +
    '</div>';
  }

  function bindArticleActions(articles) {
    $$('.article-card', $('#app')).forEach((card) => {
      const a = articles.find((x) => x.id === Number(card.dataset.aid));
      if (!a) return;
      const q = (sel) => $(sel, card);
      if (q('.art-select-cb')) q('.art-select-cb').addEventListener('change', () => {
        const cb = q('.art-select-cb');
        const id = Number(cb.dataset.aid);
        if (cb.checked) CONTENT_SELECTED.add(id); else CONTENT_SELECTED.delete(id);
        syncContentSelection(articles);
      });
      if (q('.btn-review-article')) q('.btn-review-article').addEventListener('click', () => openReviewModal(a));
      if (q('.btn-gopublish-article')) q('.btn-gopublish-article').addEventListener('click', () => { location.hash = '#/publish'; });
      if (q('.btn-resubmit-article')) q('.btn-resubmit-article').addEventListener('click', async () => {
        try {
          await api('/content/articles/' + a.id + '/review', {
            method: 'POST', body: { action: 'resubmit', reviewer: reviewerName(), note: '修改后重新提交人工审核' },
          });
          toast('已重新提交人工审核');
          render();
        } catch (e) { toast(e.message, 'err'); }
      });
      q('.btn-edit-article').addEventListener('click', () => openArticleModal(a));
      q('.btn-regen-article').addEventListener('click', async (ev) => {
        if (!confirm('按相同人群 / 平台 / 问题重新生成一篇？（会新增一篇待审核文章，不覆盖当前文章）')) return;
        const btn = ev.currentTarget;
        btn.disabled = true; btn.textContent = '生成中…';
        try {
          const r = await api('/content/articles/' + a.id + '/regenerate', { method: 'POST', body: {} });
          toast('主 Agent 正在编排重新生成…');
          pollContentJob(r.job_id, null);
        } catch (e) { toast(e.message, 'err'); btn.disabled = false; btn.textContent = '重新生成'; }
      });
      q('.btn-copy-article').addEventListener('click', async () => {
        const hashPrefix = (a.platform === 'xiaohongshu' || a.platform === 'douyin') ? '#' : '';
        const tags = (a.tags || []).map((t) => hashPrefix + t).join(' ');
        const text = a.title + '\n\n' + a.body + (tags ? '\n\n' + tags : '');
        const ok = await copyText(text);
        toast(ok ? '已复制标题 + 正文 + 标签' : '复制失败，请展开正文手动复制', ok ? 'ok' : 'err');
      });
      q('.btn-del-article').addEventListener('click', async () => {
        if (!confirm('删除文章 #' + a.id + '《' + a.title + '》？')) return;
        try { await api('/content/articles/' + a.id, { method: 'DELETE' }); toast('已删除'); render(); }
        catch (e) { toast(e.message, 'err'); }
      });
    });
  }

  async function loadContentStrategy(pid) {
    const box = $('#content-strategy-card');
    if (!box) return;
    if (!pid) { box.innerHTML = '<div class="cat-head"><h3>GEO 策略上下文</h3></div><div class="muted small">请选择商品</div>'; return; }
    try {
      const res = await Promise.all([
        api('/products/' + pid + '/content-strategy'),
        api('/products/' + pid + '/gap-tasks'),
      ]);
      const st = res[0], gaps = res[1];
      const comps = st.competitors || [], reasons = st.competitor_reasons || [], cits = st.citations || [];
      const miss = st.missing_info || [], topics = st.topics || [], tasks = gaps.tasks || [];
      const ch = (st.channel_strategy || {});
      const ss = st.source_structure || {};
      const ssBy = ss.by_type || {};
      const ssGaps = ss.gaps || [];
      box.innerHTML =
        '<div class="cat-head"><h3>GEO 策略上下文 · AI 竞品 / 引用 / 公开信息缺口 / 资料补充任务</h3>' +
        '<span class="muted small">来自 ' + esc(String(st.runs_used || 0)) + ' 条 AI 推荐分析 · 用于选题与渠道策略；缺口禁止编造</span></div>' +
        '<div class="strategy-grid">' +
          '<div class="ai-block"><div class="ai-block-title">AI 当前推荐竞品（' + comps.length + '）</div>' +
            (comps.length ? '<ul class="ai-ul">' + comps.slice(0, 5).map((c) => '<li><b>' + esc(c.name) + '</b>（' + esc(String(c.count)) + ' 次）' + (c.reasons && c.reasons[0] ? '：' + esc(c.reasons[0]) : '') + '</li>').join('') + '</ul>' : '<div class="muted small">暂无（冷启动）</div>') +
            (reasons.length ? '<div class="muted small">推荐原因：' + reasons.slice(0, 4).map(esc).join('；') + '</div>' : '') + '</div>' +
          '<div class="ai-block"><div class="ai-block-title">AI 实际引用网站/文章（' + cits.length + '）</div>' +
            (cits.length ? '<ul class="ai-ul">' + cits.slice(0, 5).map((c) => '<li>' + esc(c.site || '') + '：' + (c.url ? '<a href="' + esc(c.url) + '" target="_blank" rel="noopener">' + esc((c.title || c.url).slice(0, 36)) + '</a>' : esc((c.title || '').slice(0, 36))) + '（' + esc(String(c.count)) + ' 次）</li>').join('') + '</ul>' : '<div class="muted small">暂无引用数据</div>') + '</div>' +
          '<div class="ai-block"><div class="ai-block-title">我方公开信息缺口（' + miss.length + '）</div>' +
            (miss.length ? '<div class="muted small">' + miss.slice(0, 8).map((m) => '<span class="tag-chip">' + esc(m) + '</span>').join(' ') + '</div>' : '<div class="muted small">暂无缺口记录</div>') +
            '<div class="muted small" style="margin-top:6px">渠道策略首选：' + esc((((ch.top || {}).name) || '-')) + '（' + (ch.signals_applied ? '已结合历史信号' : '冷启动按人群顺位') + (ch.dimension_label ? '；意图维度：' + esc(ch.dimension_label) : '') + '）</div>' +
            '<div class="muted small" style="margin-top:4px">信源结构：自有/官方 ' + esc(String(ssBy.owned || 0)) + ' · 第三方 ' + esc(String(ssBy.third_party || 0)) + ' · UGC ' + esc(String(ssBy.ugc || 0)) + (ssGaps.length ? '；缺口：' + ssGaps.map((g) => esc(g.title)).join('；') : '') + '</div></div>' +
          '<div class="ai-block"><div class="ai-block-title">资料补充任务（' + tasks.length + '）</div>' +
            (tasks.length ? '<ul class="ai-ul gap-list">' + tasks.slice(0, 8).map((t) =>
              '<li><span class="tag ' + (t.status === 'resolved' ? 'verified' : '') + '">' + esc(t.status) + '</span> ' + esc(t.title) +
              ' <button class="btn btn-sm btn-gap-toggle" data-gid="' + t.id + '" data-next="' + (t.status === 'resolved' ? 'open' : 'resolved') + '">' + (t.status === 'resolved' ? '重新打开' : '标记已补充') + '</button></li>').join('') + '</ul>'
              : '<div class="muted small">暂无资料补充任务</div>') + '</div>' +
        '</div>' +
        (topics.length ? '<div class="muted small" style="margin-top:8px">建议选题：' + topics.slice(0, 4).map((t) => '<span class="tag-chip" title="' + esc(t.reason || '') + '">' + esc(t.topic.slice(0, 42)) + '</span>').join(' ') + '</div>' : '');
      $$('.btn-gap-toggle', box).forEach((btn) => btn.addEventListener('click', async () => {
        try {
          await api('/gap-tasks/' + btn.dataset.gid, { method: 'PATCH', body: { status: btn.dataset.next } });
          toast('资料补充任务已更新');
          loadContentStrategy(pid);
        } catch (e) { toast(e.message, 'err'); }
      }));
    } catch (e) {
      box.innerHTML = '<div class="cat-head"><h3>GEO 策略上下文</h3></div><div class="muted small">加载失败：' + esc(e.message) + '</div>';
    }
  }

  async function viewContent() {
    const res = await Promise.all([api('/products'), api('/content/articles'), api('/content/review-summary')]);
    const products = res[0], articles = res[1], summary = res[2] || {};
    syncContentSelection(articles);
    const personas = META.personas || [];
    const platforms = META.platforms || [];
    if (!CONTENT_FORM.productId || !products.some((p) => String(p.id) === String(CONTENT_FORM.productId))) {
      CONTENT_FORM.productId = products.length ? String(products[0].id) : '';
      CONTENT_FORM.questions = [];
      CONTENT_FORM.selected = {};
    }
    if (!personas.some((p) => p.key === CONTENT_FORM.persona)) {
      CONTENT_FORM.persona = personas.length ? personas[0].key : 'student';
    }

    const filtered = articles.filter((a) =>
      (!CONTENT_FILTER.platform || a.platform === CONTENT_FILTER.platform) &&
      (!CONTENT_FILTER.persona || a.persona === CONTENT_FILTER.persona) &&
      (!CONTENT_FILTER.status || a.status === CONTENT_FILTER.status));
    const platSet = new Set(articles.map((a) => a.platform));
    const pendN = summary.pending_review || 0;
    const appN = summary.approved || 0;
    const rejN = summary.rejected || 0;

    const prodOpts = products.map((p) =>
      '<option value="' + p.id + '"' + (String(p.id) === String(CONTENT_FORM.productId) ? ' selected' : '') + '>#' + p.id + ' ' + esc(p.name) + '</option>').join('');
    const personaOpts = personas.map((p) =>
      '<option value="' + esc(p.key) + '"' + (p.key === CONTENT_FORM.persona ? ' selected' : '') + '>' + esc(p.name) + '（' + esc(p.age || '') + '）</option>').join('') +
      '<option value="custom"' + (CONTENT_FORM.persona === 'custom' ? ' selected' : '') + '>自定义人群…</option>';
    const platFilterOpts = '<option value="">全部平台</option>' + platforms.map((p) =>
      '<option value="' + esc(p.key) + '"' + (CONTENT_FILTER.platform === p.key ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('');
    const persFilterOpts = '<option value="">全部人群</option>' + personas.map((p) =>
      '<option value="' + esc(p.key) + '"' + (CONTENT_FILTER.persona === p.key ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('');
    const statusFilterOpts = [
      ['', '全部状态'], ['pending_review', '待人工审核'], ['approved', '审核通过'], ['rejected', '已驳回'],
    ].map(([v, label]) =>
      '<option value="' + v + '"' + (CONTENT_FILTER.status === v ? ' selected' : '') + '>' + label + '</option>').join('');

    const pipeline = ['① 人群洞察', '② 平台策略', '③ 问题策划', '④ 内容写作', '⑤ 事实核对', '⑥ 合规审核', '⑦ 人工审核调度', '⑧ 人工审核'];
    const pipelineHtml = pipeline.map((s, i) =>
      (i ? '<span class="arr">→</span>' : '') +
      '<span class="pipe-node' + (i === pipeline.length - 1 ? ' pipe-human' : '') + '">' + s + '</span>').join('');

    $('#app').innerHTML =
      '<header class="page-head">' +
        '<div><h1>内容生产 · 多Agent编排</h1>' +
        '<p class="muted">主 Agent 编排 7 个子 Agent（每步自主检索并选用技能库里的 skill），按人群 → 平台 → 问题 → 写作 → 事实核对 → 合规检查 → 提交人工审核；<b>生成后必须人工审核通过才可发布</b></p></div>' +
      '</header>' +
      '<section class="stats-grid">' +
        '<div class="stat"><div class="stat-num">' + (summary.total || articles.length) + '</div><div class="stat-label">文章总数</div></div>' +
        '<div class="stat"><div class="stat-num" style="color:#b45309">' + pendN + '</div><div class="stat-label">待人工审核</div></div>' +
        '<div class="stat"><div class="stat-num" style="color:#15803d">' + appN + '</div><div class="stat-label">审核通过</div></div>' +
        '<div class="stat"><div class="stat-num" style="color:#b91c1c">' + rejN + '</div><div class="stat-label">已驳回</div></div>' +
        '<div class="stat"><div class="stat-num">' + platSet.size + '/' + platforms.length + '</div><div class="stat-label">覆盖平台</div></div>' +
      '</section>' +
      '<section class="card studio">' +
        '<div class="cat-head"><h3>生成工作流（主 Agent 编排）</h3><span class="muted small">每个子 Agent 都会在技能库中检索并选用最合适的 skill，选择依据写入编排记录</span></div>' +
        '<div class="orch-pipeline">' + pipelineHtml + '</div>' +
        '<div class="studio-steps">' +
          '<div class="studio-step"><div class="step-no">1</div><div class="step-body">' +
            '<div class="step-title">选择商品 &amp; 目标人群</div>' +
            '<div class="row">' +
              '<select id="cf-product" class="grow">' + prodOpts + '</select>' +
              '<select id="cf-persona" class="grow">' + personaOpts + '</select>' +
            '</div>' +
            '<textarea id="cf-custom" rows="2" class="hidden" style="margin-top:8px" placeholder="自定义人群描述：例如 25~35 岁租房独居、注重生活品质的年轻上班族；或 帮退休父母挑风扇的子女"></textarea>' +
            '<div id="persona-desc" class="persona-desc muted small"></div>' +
          '</div></div>' +
          '<div class="studio-step"><div class="step-no">2</div><div class="step-body">' +
            '<div class="step-title">平台策略 <span class="muted small" style="font-weight:400">（按人群活跃渠道排序，可点击手动切换）</span></div>' +
            '<div id="plat-options" class="plat-options"><div class="muted small">匹配平台中…</div></div>' +
            '<div id="plat-hint" class="plat-hint"></div>' +
          '</div></div>' +
          '<div class="studio-step"><div class="step-no">3</div><div class="step-body">' +
            '<div class="step-title">文章要回应的用户问题 <span class="muted small" style="font-weight:400">（来自模块二问题库，默认勾选重点问题）</span></div>' +
            '<div id="studio-questions"><div class="muted small">加载问题库…</div></div>' +
          '</div></div>' +
          '<div class="studio-step"><div class="step-no">4</div><div class="step-body">' +
            '<div class="step-title">补充要求（可选）&amp; 生成（完成后自动进入待人工审核）</div>' +
            '<div class="row">' +
              '<input id="cf-extra" class="grow" placeholder="如：突出宿舍场景、语气更口语化；不要提及知识库没有的功能" value="' + esc(CONTENT_FORM.extra || '') + '">' +
              '<button class="btn btn-primary" id="btn-generate-content">生成并提交审核</button>' +
            '</div>' +
          '</div></div>' +
        '</div>' +
        '<div id="content-live" class="job-live hidden"></div>' +
      '</section>' +
      '<section class="card" id="batch-studio">' +
        '<div class="cat-head"><h3>批量生成 · 一次产出多篇</h3><span class="muted small">按「人群 × 平台」矩阵一次性排队生成，每篇独立走完整 Agent 链路 + 事实核验 → 待人工审核；问题取第 3 步勾选（默认重点问题）</span></div>' +
        '<div class="batch-cols">' +
          '<div><div class="batch-label">人群（可多选）</div><div id="batch-personas" class="batch-chips"></div></div>' +
          '<div><div class="batch-label">平台（可多选；停用渠道不可选）</div><div id="batch-platforms" class="batch-chips"></div></div>' +
        '</div>' +
        '<label class="batch-check"><input type="checkbox" id="batch-split" checked> 多篇时把所选问题按组合轮流分配（不勾选 = 每篇都回应同一组问题）</label>' +
        '<div class="row" style="margin-top:8px;align-items:center">' +
          '<span class="muted small grow" id="batch-preview"></span>' +
          '<button class="btn btn-primary" id="btn-generate-batch">批量生成</button>' +
        '</div>' +
        '<div id="batch-live" class="job-live hidden"></div>' +
      '</section>' +
      '<section class="card" id="content-strategy-card"><div class="cat-head"><h3>GEO 策略上下文 · AI 竞品 / 引用 / 公开信息缺口 / 资料补充任务</h3></div><div class="muted small">加载中…</div></section>' +
      '<section>' +
        '<div class="section-head"><h2>文章与审核队列</h2><span class="muted small">共 ' + articles.length + ' 篇' +
          (pendN ? ' · 待人工审核 ' + pendN + ' 篇' + (summary.pending_with_warnings ? '（其中 ' + summary.pending_with_warnings + ' 篇含编造风险提醒）' : '') : '') + '</span></div>' +
        '<div class="content-filters">' +
          '<select id="cf-filter-status">' + statusFilterOpts + '</select>' +
          '<select id="cf-filter-platform">' + platFilterOpts + '</select>' +
          '<select id="cf-filter-persona">' + persFilterOpts + '</select>' +
          '<span class="muted small">单篇点「人工审核」查看报告；也可勾选多篇批量通过 / 驳回（逐篇事实核验，失败原因单独列出）</span>' +
        '</div>' +
        '<div class="batch-review-bar">' +
          '<label class="batch-check"><input type="checkbox" id="chk-select-all-pending"> 全选待审核</label>' +
          '<span class="muted small" id="batch-review-count">已选 ' + CONTENT_SELECTED.size + ' 篇</span>' +
          '<input id="batch-reviewer" placeholder="审核员" value="' + esc(reviewerName()) + '" style="width:120px">' +
          '<span class="grow"></span>' +
          '<button class="btn btn-ok btn-sm" id="btn-batch-approve">批量通过</button>' +
          '<button class="btn btn-danger-ghost btn-sm" id="btn-batch-reject">批量驳回</button>' +
        '</div>' +
        (filtered.length ? filtered.map((a, i) => articleCard(a, i)).join('')
          : '<div class="empty-card">' + (articles.length ? '当前筛选条件下没有文章。' :
            '还没有生成文章。在上方选好人群、平台和用户问题，点「生成并提交审核」，主 Agent 会编排 7 个子 Agent 产出文章并送入待人工审核队列。') + '</div>') +
      '</section>';

    updatePersonaDesc();
    loadPlatformRecommend();
    loadStudioQuestions();
    loadContentStrategy(CONTENT_FORM.productId);
    renderBatchStudio(personas, platforms);
    if (BATCH_LAST_HTML) {
      const bl = $('#batch-live');
      if (bl) { bl.classList.remove('hidden'); bl.innerHTML = BATCH_LAST_HTML; }
    }

    $('#cf-product').addEventListener('change', (e) => {
      CONTENT_FORM.productId = e.target.value;
      CONTENT_FORM.questions = [];
      CONTENT_FORM.selected = {};
      CONTENT_FORM.customizedQuestions = false;
      CONTENT_FORM.platform = '';
      loadStudioQuestions();
      loadPlatformRecommend();
      loadContentStrategy(CONTENT_FORM.productId);
    });
    $('#cf-persona').addEventListener('change', (e) => {
      CONTENT_FORM.persona = e.target.value;
      CONTENT_FORM.platform = '';
      updatePersonaDesc();
      loadPlatformRecommend();
      if (e.target.value === 'custom') {
        const el = $('#cf-custom');
        if (el) el.focus();
      }
    });
    $('#cf-custom').addEventListener('change', () => {
      if (CONTENT_FORM.persona === 'custom') {
        CONTENT_FORM.platform = '';
        loadPlatformRecommend();
      }
    });
    $('#cf-extra').addEventListener('input', (e) => { CONTENT_FORM.extra = e.target.value; });
    $('#cf-filter-status').addEventListener('change', (e) => { CONTENT_FILTER.status = e.target.value; render(); });
    $('#cf-filter-platform').addEventListener('change', (e) => { CONTENT_FILTER.platform = e.target.value; render(); });
    $('#cf-filter-persona').addEventListener('change', (e) => { CONTENT_FILTER.persona = e.target.value; render(); });

    $('#btn-generate-content').addEventListener('click', async () => {
      const btn = $('#btn-generate-content');
      if (!CONTENT_FORM.productId) return toast('请先选择商品', 'warn');
      const ids = Object.keys(CONTENT_FORM.selected).filter((k) => CONTENT_FORM.selected[k]).map(Number);
      if (!ids.length) return toast('请至少勾选一个用户问题（推荐勾选 ★ 重点问题）', 'warn');
      const custom = CONTENT_FORM.persona === 'custom' ? ((($('#cf-custom') && $('#cf-custom').value) || '').trim()) : '';
      if (CONTENT_FORM.persona === 'custom' && !custom) return toast('请填写自定义人群描述', 'warn');
      const body = {
        persona: CONTENT_FORM.persona,
        platform: CONTENT_FORM.platform || '',
        question_ids: CONTENT_FORM.customizedQuestions ? ids : [],
        extra: ((($('#cf-extra') && $('#cf-extra').value) || '').trim()),
        custom_persona: custom,
      };
      btn.disabled = true; btn.textContent = '主Agent 编排中…';
      try {
        const r = await api('/products/' + CONTENT_FORM.productId + '/content/generate', { method: 'POST', body: body });
        toast('主 Agent 已启动：7 个子 Agent 依次执行 → 提交人工审核');
        pollContentJob(r.job_id, btn);
      } catch (e) { toast(e.message, 'err'); btn.disabled = false; btn.textContent = '生成并提交审核'; }
    });

    const bsplit = $('#batch-split');
    if (bsplit) bsplit.addEventListener('change', () => { updateBatchPreview(); });
    const bbtn = $('#btn-generate-batch');
    if (bbtn) bbtn.addEventListener('click', async () => {
      const pid = CONTENT_FORM.productId;
      if (!pid) return toast('请先选择商品', 'warn');
      const psel = $$('#batch-personas input:checked').map((i) => i.dataset.bkey);
      const plsel = $$('#batch-platforms input:checked').map((i) => i.dataset.bkey);
      if (!psel.length || !plsel.length) return toast('请至少勾选一个人群和一个平台', 'warn');
      if (psel.length * plsel.length > 12) return toast('单次批量上限 12 篇：当前 ' + (psel.length * plsel.length) + ' 篇，请减少勾选', 'warn');
      const ids = Object.keys(CONTENT_FORM.selected).filter((k) => CONTENT_FORM.selected[k]).map(Number);
      const keyIds = (CONTENT_FORM.questions || []).filter((q) => q.is_key).map((q) => q.id);
      const useIds = (CONTENT_FORM.customizedQuestions && ids.length) ? ids : keyIds;
      bbtn.disabled = true; bbtn.textContent = '批量排队中…';
      BATCH_LAST_HTML = '';
      try {
        const r = await api('/products/' + pid + '/content/generate-batch', { method: 'POST', body: {
          personas: psel,
          platforms: plsel,
          question_ids: useIds,
          split_questions: !!($('#batch-split') && $('#batch-split').checked),
          extra: ((($('#cf-extra') && $('#cf-extra').value) || '').trim()),
          custom_persona: '',
        } });
        toast('已排队 ' + r.total + ' 篇（批次 ' + r.batch_id + '），每篇独立生成并进入待人工审核');
        pollBatchJobs(r);
      } catch (e) { toast(e.message, 'err'); bbtn.disabled = false; bbtn.textContent = '批量生成'; }
    });

    bindArticleActions(articles);
    syncContentSelection(articles);
    const allPending = $('#chk-select-all-pending');
    if (allPending) allPending.addEventListener('change', () => {
      $$('.art-select-cb', $('#app')).forEach((cb) => {
        cb.checked = allPending.checked;
        const id = Number(cb.dataset.aid);
        if (allPending.checked) CONTENT_SELECTED.add(id); else CONTENT_SELECTED.delete(id);
      });
      syncContentSelection(articles);
    });
    const batchReview = async (action) => {
      const ids = Array.from(CONTENT_SELECTED);
      if (!ids.length) return toast('请先勾选待审核文章', 'warn');
      const reviewer = (($('#batch-reviewer') && $('#batch-reviewer').value) || '').trim() || reviewerName();
      let note = '';
      if (action === 'reject') {
        note = (window.prompt('批量驳回原因（必填，会写入每篇文章审核记录）：') || '').trim();
        if (!note) return toast('驳回必须填写审核意见', 'warn');
      } else if (!confirm('确认批量通过所选 ' + ids.length + ' 篇文章？逐篇重新执行事实核验、标题差异化与版本绑定；不合规的会单独失败并列出。')) {
        return;
      }
      try { localStorage.setItem('geo_reviewer', reviewer); } catch (e) { /* ignore */ }
      const btns = [$('#btn-batch-approve'), $('#btn-batch-reject')];
      btns.forEach((b) => { if (b) b.disabled = true; });
      try {
        const r = await api('/content/articles/review-batch', { method: 'POST', body: { article_ids: ids, action: action, reviewer: reviewer, note: note } });
        toast((action === 'approve' ? '批量通过' : '批量驳回') + '：成功 ' + r.succeeded + ' / ' + r.total + (r.failed ? '，失败 ' + r.failed : ''), r.failed ? 'warn' : 'ok');
        CONTENT_SELECTED.clear();
        if (r.failed) showBatchResultModal('批量审核结果', r.results, 'article_id');
        render();
      } catch (e) {
        toast(e.message, 'err');
        btns.forEach((b) => { if (b) b.disabled = false; });
      }
    };
    const bApprove = $('#btn-batch-approve'), bReject = $('#btn-batch-reject');
    if (bApprove) bApprove.addEventListener('click', () => batchReview('approve'));
    if (bReject) bReject.addEventListener('click', () => batchReview('reject'));
  }

  /* ---------------- 批量生成（v0.7.2：一次产出多篇） ---------------- */
  function batchSelectedCounts() {
    const pn = $$('#batch-personas input:checked').length;
    const pln = $$('#batch-platforms input:checked').length;
    return { pn: pn, pln: pln };
  }

  function updateBatchPreview() {
    const el = $('#batch-preview');
    if (!el) return;
    const c = batchSelectedCounts();
    const n = c.pn * c.pln;
    let extra = '';
    if (n > 12) extra = ' <span class="delta-down">超过单次上限 12 篇，请减少勾选</span>';
    else if (n > 0) extra = '（' + c.pn + ' 人群 × ' + c.pln + ' 平台；每篇独立生成 → 待人工审核）';
    el.innerHTML = '将生成 <b>' + n + '</b> 篇' + extra;
  }

  function renderBatchStudio(personas, platforms) {
    if (!BATCH_FORM.personas) {
      BATCH_FORM.personas = {};
      ['value_buyer', 'student', 'senior'].forEach((k) => { BATCH_FORM.personas[k] = true; });
    }
    if (!BATCH_FORM.platforms) {
      BATCH_FORM.platforms = {};
      ['zhihu', 'toutiao', 'smzdm'].forEach((k) => { BATCH_FORM.platforms[k] = true; });
    }
    const pbox = $('#batch-personas');
    const plbox = $('#batch-platforms');
    if (pbox) {
      pbox.innerHTML = personas.map((p) =>
        '<label class="batch-chip' + (BATCH_FORM.personas[p.key] ? ' on' : '') + '"><input type="checkbox" data-bkey="' + esc(p.key) + '"' + (BATCH_FORM.personas[p.key] ? ' checked' : '') + '>' + esc(p.name) + '</label>').join('');
      $$('input', pbox).forEach((inp) => inp.addEventListener('change', () => {
        BATCH_FORM.personas[inp.dataset.bkey] = inp.checked;
        inp.parentElement.classList.toggle('on', inp.checked);
        updateBatchPreview();
      }));
    }
    if (plbox) {
      plbox.innerHTML = platforms.map((p) => {
        const dis = !!PUBLISH_DISABLED[p.key];
        const on = !dis && !!BATCH_FORM.platforms[p.key];
        return '<label class="batch-chip' + (on ? ' on' : '') + (dis ? ' dis' : '') + '" title="' + (dis ? esc(PUBLISH_DISABLED[p.key] || '已停用') : '') + '"><input type="checkbox" data-bkey="' + esc(p.key) + '"' + (on ? ' checked' : '') + (dis ? ' disabled' : '') + '>' + esc(p.name) + (dis ? '（停用）' : '') + '</label>';
      }).join('');
      $$('input', plbox).forEach((inp) => inp.addEventListener('change', () => {
        BATCH_FORM.platforms[inp.dataset.bkey] = inp.checked;
        inp.parentElement.classList.toggle('on', inp.checked);
        updateBatchPreview();
      }));
    }
    updateBatchPreview();
  }

  async function pollBatchJobs(batch) {
    const box = $('#batch-live');
    const btn = $('#btn-generate-batch');
    const jobs = batch.jobs || [];
    const label = (s) => ({ pending: '排队中', running: '生成中', success: '已完成', failed: '失败', error: '失败' }[s] || s);
    const started = Date.now();
    if (box) box.classList.remove('hidden');
    while (Date.now() - started < 20 * 60 * 1000) {
      let states = [];
      try {
        states = await Promise.all(jobs.map((j) => api('/jobs/' + j.job_id).catch(() => ({ status: 'failed', log: '查询失败' }))));
      } catch (e) { break; }
      const rows = jobs.map((j, i) => {
        const st = states[i] || {};
        const sq = (j.question_ids || []).join(',') || '重点问题';
        return '<tr><td>#' + j.job_id + '</td><td>' + esc(j.persona_label || j.persona) + '</td><td>' + esc(j.platform_label || j.platform) + '</td><td class="small">' + esc(sq) + '</td><td><span class="badge job-' + esc(st.status || 'pending') + '">' + esc(label(st.status || 'pending')) + '</span></td></tr>';
      }).join('');
      const doneN = states.filter((s) => ['success', 'failed', 'error'].includes((s || {}).status)).length;
      const html = '<div class="job-live-head"><span class="badge job-running">批量任务 ' + esc(batch.batch_id) + '</span><span class="muted small">已完成 ' + doneN + ' / ' + jobs.length + ' 篇（每篇完成后自动进入待人工审核）</span></div>' +
        '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>任务</th><th>人群</th><th>平台</th><th>问题 ID</th><th>状态</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
      BATCH_LAST_HTML = html;
      if (box) box.innerHTML = html;
      if (doneN >= jobs.length) {
        if (btn) { btn.disabled = false; btn.textContent = '批量生成'; }
        const ok = states.filter((s) => (s || {}).status === 'success').length;
        toast('批量生成完成：成功 ' + ok + ' / ' + jobs.length + ' 篇');
        setTimeout(() => { try { render(); } catch (e) {} }, 600);
        return;
      }
      await new Promise((res) => setTimeout(res, 5000));
    }
    if (btn) { btn.disabled = false; btn.textContent = '批量生成'; }
    toast('批量任务仍在后台执行，稍后刷新页面查看结果', 'warn');
  }

  /* ---------------- 发布中心（模块六：发布主Agent → 浏览器发布子Agent） ---------------- */
  function pubBadge(status) {
    const s = status || 'queued';
    return '<span class="badge ' + (PUB_STATUS_BADGE[s] || 'draft') + '">' + (PUB_STATUS_LABEL[s] || s) + '</span>';
  }

  function pubPackageText(p) {
    const pkg = p.package || {};
    const prefix = pkg.hashtag_prefix || '';
    const tags = (pkg.tags || []).map((t) => prefix + t).join(' ');
    return (pkg.title_platform || pkg.title || '') + '\n\n' + (pkg.body || '') + (tags ? '\n\n' + tags : '');
  }

  function openPublishModal(a) {
    const platforms = (META.platforms || []).filter((p) => !PUBLISH_DISABLED[p.key]);
    const preferred = PUBLISH_DISABLED[a.platform] ? (platforms[0] || {}).key : a.platform;
    const opts = platforms.map((p) =>
      '<option value="' + esc(p.key) + '"' + (p.key === preferred ? ' selected' : '') + '>' + esc(p.name) + (p.key === a.platform ? '（文章原平台）' : '') + '</option>').join('');
    openModal(
      '<h3>生成发布任务 · 文章 #' + a.id + '</h3>' +
      '<div class="review-brief">' +
        '<div class="review-title">' + esc(a.title) + '</div>' +
        '<div class="muted small">' + esc(a.platform_label) + ' · ' + esc(a.persona_label) + ' · ' + a.word_count + ' 字 · 人工审核已通过</div>' +
        '<div class="art-ok-line" style="margin-top:6px">发布主 Agent 将：① 发布前检查 → ② 组装发布包 → ③ 封面制作子Agent 生成参数快照封面 → ④ 浏览器发布子Agent 选平台技能并生成操作计划；随后由本机 Chrome 的浏览器发布子Agent 执行（含原生上传封面/配图），公开发布前会再次向你确认。</div>' +
      '</div>' +
      '<div class="form-grid" style="grid-template-columns:1fr;margin-top:12px">' +
        '<label>目标平台<select id="pub-platform">' + opts + '</select></label>' +
        '<label>目标账号 / 备注（可选）<input id="pub-account" placeholder="例如：美的官方号；备注仅作发布记录，不参与登录"></label>' +
      '</div>' +
      '<div class="modal-actions">' +
        '<button class="btn" id="pub-cancel">取消</button>' +
        '<button class="btn btn-primary" id="pub-create">生成发布任务</button>' +
      '</div>');
    const m = $('.modal');
    if (m) m.classList.add('modal-wide');
    $('#pub-cancel').addEventListener('click', closeModal);
    $('#pub-create').addEventListener('click', async () => {
      const platform = $('#pub-platform').value;
      const account = ($('#pub-account').value || '').trim();
      const btn = $('#pub-create');
      btn.disabled = true; btn.textContent = '发布主Agent 编排中…';
      try {
        const p = await api('/content/articles/' + a.id + '/publish', { method: 'POST', body: { platform: platform, account: account } });
        toast('发布任务 #' + p.id + ' 已生成：浏览器技能「' + p.skill_name + '」，等待浏览器发布子Agent执行');
        closeModal();
        render();
      } catch (e) { toast(e.message, 'err'); btn.disabled = false; btn.textContent = '生成发布任务'; }
    });
  }

  function publicationCard(p, idx) {
    const meta = p.meta || {};
    const plan = p.plan || [];
    const pre = p.preflight || {};
    const pkg = p.package || {};
    const orch = meta.orchestration || {};
    const steps = orch.steps || [];
    const checks = pre.checks || [];
    const warns = checks.filter((c) => c.status === 'warn').length;
    const canCancel = p.status === 'queued';
    const canRetry = p.status === 'failed' || p.status === 'canceled';
    const canCopyPrompt = p.status === 'queued' || p.status === 'processing';
    return '<div class="card pub-card" data-pid="' + p.id + '">' +
      '<div class="art-head">' +
        '<span class="plat-badge plat-' + esc(p.platform) + '">' + esc(p.platform_label) + '</span>' +
        pubBadge(p.status) +
        '<span class="skill-chip">浏览器技能：' + esc(p.skill_name || '-') + '</span>' +
        '<span class="tag-soft" title="发布任务绑定的文章版本与商品快照哈希">绑定文章 v' + esc(String(p.article_version || 1)) +
          ' · 快照 ' + esc((p.product_snapshot_hash || '').slice(0, 8)) + '</span>' +
        (p.account ? '<span class="tag-soft">账号/备注：' + esc(p.account) + '</span>' : '') +
        '<span class="muted small art-id">任务 #' + p.id + ' · 文章 #' + p.article_id + ' · ' + fmtTime(p.created_at) + '</span>' +
      '</div>' +
      '<div class="art-title-row">' +
        '<h4 class="art-title">' + esc(p.article_title || pkg.title || '') + '</h4>' +
        '<div class="art-ops">' +
          (canCopyPrompt ? '<button class="btn btn-sm btn-primary btn-copy-prompt">复制给浏览器子Agent</button>' : '') +
          '<button class="btn btn-sm btn-copy-pkg">复制发布包</button>' +
          (canCancel ? '<button class="btn btn-sm btn-danger-ghost btn-cancel-pub">取消任务</button>' : '') +
          (canRetry ? '<button class="btn btn-sm btn-retry-pub">重新发布</button>' : '') +
        '</div>' +
      '</div>' +
      (pkg.title_platform && pkg.title_platform !== pkg.title
        ? '<div class="art-summary muted small">发布标题（平台版）：' + esc(pkg.title_platform) + '</div>' : '') +
      '<div class="art-foot small">' +
        '<span class="' + (warns ? 'art-warn-flag' : 'art-ok-flag') + '">发布前检查：' + esc(pre.summary || '-') + '</span>' +
        (pkg.body_chars ? '<span class="muted"> · 发布包：标题 ' + esc(String(pkg.title_platform ? pkg.title_platform.length : (pkg.title_chars || 0))) + ' 字 / 正文 ' + esc(String(pkg.body_chars)) + ' 字 / 标签 ' + (pkg.tags || []).length + ' 个</span>' : '') +
        (p.url ? '<span class="muted"> · 链接：<a href="' + esc(p.url) + '" target="_blank" rel="noopener">' + esc(p.url) + '</a></span>' : '') +
        (p.post_id ? '<span class="muted"> · 作品ID：' + esc(p.post_id) + '</span>' : '') +
        (p.result_note ? '<span class="muted"> · 备注：' + esc(p.result_note) + '</span>' : '') +
        (p.worker ? '<span class="muted"> · 执行者：' + esc(p.worker) + '</span>' : '') +
      '</div>' +
      (p.status === 'queued'
        ? '<div class="pub-wait">等待「浏览器发布子Agent」领取：由本机 Chrome 按下方计划操作；点「复制给浏览器子Agent」可把任务指令交给 WorkBuddy 子Agent。发布前必须经你确认（未确认只能存草稿）。</div>'
        : '') +
      (p.status === 'processing'
        ? '<div class="pub-wait processing">浏览器发布子Agent 执行中' + (p.worker ? '（' + esc(p.worker) + '）' : '') + '：发布前请确认' + (p.claimed_at ? ' · 领取于 ' + fmtTime(p.claimed_at) : '') + '</div>'
        : '') +
      '<details class="art-details"' + (idx === 0 ? ' open' : '') + '>' +
        '<summary>发布前检查 / 发布包 / 浏览器操作计划 / 编排链路</summary>' +
        '<div class="pub-brief">' +
          (checks.length
            ? '<div class="art-block"><div class="ai-block-title">发布前检查（' + esc(pre.summary || '') + '）</div><ul class="preflight-list">' +
              checks.map((c) => '<li class="' + (c.status === 'warn' ? 'warn' : 'pass') + '"><span class="pf-dot">' + (c.status === 'warn' ? '!' : '✓') + '</span><b>' + esc(c.item) + '</b>：' + esc(c.detail) + '</li>').join('') +
              '</ul></div>'
            : '') +
          (pkg.title_platform || pkg.body
            ? '<div class="art-block"><div class="ai-block-title">发布包（待发布内容）</div>' +
              '<div class="pub-pkg"><div class="pub-pkg-title">标题：' + esc(pkg.title_platform || pkg.title || '') + '</div>' +
              (pkg.title_platform && pkg.title_platform !== pkg.title ? '<div class="muted small">原标题：' + esc(pkg.title || '') + '（按平台上限自动截短）</div>' : '') +
              '<div class="pub-pkg-tags">' + (pkg.tags || []).map((t) => '<span class="tag-chip">' + esc((pkg.hashtag_prefix || '') + t) + '</span>').join('') + '</div>' +
              '<div class="art-body">' + esc(pkg.body || '') + '</div>' +
              (pkg.cover_text ? '<div class="muted small" style="margin-top:6px">封面/配图建议：' + esc(pkg.cover_text) + '</div>' : '') +
              '</div></div>'
            : '') +
          (plan.length
            ? '<div class="art-block"><div class="ai-block-title">浏览器发布子Agent 操作计划（' + plan.length + ' 步，随任务下发）</div><ol class="plan-list">' +
              plan.map((st) => '<li class="plan-step' + (st.confirm_required ? ' plan-confirm' : '') + '"><span class="plan-no">' + esc(String(st.order)) + '</span><div><b>' + esc(st.action_label || PLAN_ACTION_LABEL[st.action] || st.action) + '</b>' +
                (st.target ? ' <span class="tag-soft">' + esc(st.target) + '</span>' : '') +
                (st.confirm_required ? ' <span class="confirm-flag">需人工确认</span>' : '') +
                '<div class="muted small">' + esc(st.detail || '') + '</div>' +
                ((typeof st.value === 'string' && st.value && st.value.length <= 100) ? '<div class="plan-val">' + esc(st.value) + '</div>' : '') +
                (Array.isArray(st.value) ? '<div class="plan-val">' + esc(st.value.join(' / ')) + '</div>' : '') +
                '</div></li>').join('') + '</ol></div>'
            : '') +
          (steps.length
            ? '<div class="art-block"><div class="ai-block-title">发布主 Agent 编排链路（' + esc((orch.orchestrator || {}).name || 'GEO 发布主 Agent') + '）</div><ol class="orch-steps">' +
              steps.map((st) => '<li class="orch-step"><span class="step-ord">' + esc(String(st.order)) + '</span><div class="step-main"><div><b>' + esc((st.agent || {}).name || '') + '</b> → <span class="skill-chip">' + esc((st.skill || {}).name || '') + ' v' + esc((st.skill || {}).version || '1.0') + '</span><span class="skill-score">匹配 ' + esc(String((st.skill || {}).score)) + '</span><span class="muted small"> · ' + esc(String(st.duration_ms)) + 'ms</span></div><div class="muted small">' + esc(st.summary || '') + '</div></div></li>').join('') +
              '</ol></div>'
            : '') +
          ((p.evidence || []).length
            ? '<div class="art-block"><div class="ai-block-title">发布证据 / 回填</div><ul class="preflight-list">' +
              p.evidence.map((e) => '<li class="pass"><span class="pf-dot">✓</span><b>' + esc(e.type || 'note') + '</b>：' + esc(e.value || '') + '</li>').join('') +
              '</ul></div>'
            : '') +
        '</div>' +
      '</details>' +
    '</div>';
  }

  function bindPublicationActions(tasks) {
    $$('.pub-card', $('#app')).forEach((card) => {
      const p = tasks.find((x) => x.id === Number(card.dataset.pid));
      if (!p) return;
      const q = (sel) => $(sel, card);
      q('.btn-copy-pkg').addEventListener('click', async () => {
        const ok = await copyText(pubPackageText(p));
        toast(ok ? '已复制发布包（平台版标题 + 正文 + 标签）' : '复制失败，请展开手动复制', ok ? 'ok' : 'err');
      });
      if (q('.btn-copy-prompt')) q('.btn-copy-prompt').addEventListener('click', async () => {
        const base = location.origin;
        const entry = (((p.meta || {}).platform_meta || {}).entry_url) || '';
        const prompt = [
          '你是 GEO「浏览器发布子Agent」。请先加载 workbuddy-browser-use 浏览器技能并遵守其安全规则，再执行发布任务 #' + p.id + '：',
          '1) 调用 API 领取任务：POST ' + base + '/api/publish/tasks/' + p.id + '/claim  body: {"worker":"workbuddy-browser-subagent"}（返回发布包 package、浏览器技能 browser_skill、操作计划 plan、预检 preflight）；',
          '2) 按返回的浏览器技能「' + (p.skill_name || p.skill_id) + '」与操作计划，在本机 Chrome（复用已登录会话）打开 ' + entry + ' 填写发布包内容；',
          '3) 未登录请暂停让我本人登录，不得代填验证码；对外点击「发布」前必须向我展示平台/账号/标题/预检提醒并取得我的明确确认，未确认则保存草稿（draft_saved）；',
          '4) 完成后回填：POST ' + base + '/api/publish/tasks/' + p.id + '/result  body: {"status":"published|draft_saved|failed","url":"","post_id":"","note":"","worker":"workbuddy-browser-subagent","evidence":[]}。',
        ].join('\n');
        const ok = await copyText(prompt);
        toast(ok ? '已复制浏览器发布子Agent 执行指令（含任务 #' + p.id + '）' : '复制失败', ok ? 'ok' : 'err');
      });
      if (q('.btn-cancel-pub')) q('.btn-cancel-pub').addEventListener('click', async () => {
        if (!confirm('取消发布任务 #' + p.id + '？')) return;
        try { await api('/publish/tasks/' + p.id + '/cancel', { method: 'POST', body: {} }); toast('已取消发布任务'); render(); }
        catch (e) { toast(e.message, 'err'); }
      });
      if (q('.btn-retry-pub')) q('.btn-retry-pub').addEventListener('click', async () => {
        try {
          const r = await api('/content/articles/' + p.article_id + '/publish', { method: 'POST', body: { platform: p.platform, account: p.account || '' } });
          toast('已重新生成发布任务 #' + r.id + '（技能：' + r.skill_name + '）');
          render();
        } catch (e) { toast(e.message, 'err'); }
      });
    });
  }

  async function viewPublish() {
    const res = await Promise.all([
      api('/content/articles?status=approved'),
      api('/publish/tasks'),
      api('/publish/summary'),
      api('/publish/queue'),
    ]);
    const articles = res[0], tasks = res[1], summary = res[2] || {}, queue = res[3] || {};
    PUBLISH_DISABLED = summary.disabled_platforms || {};
    syncPubSelection(articles);
    const platforms = META.platforms || [];
    const disabledKeys = Object.keys(PUBLISH_DISABLED);
    const enabledPlatforms = platforms.filter((p) => !PUBLISH_DISABLED[p.key]);
    const filtered = tasks.filter((p) => !PUB_FILTER.status || p.status === PUB_FILTER.status);
    const statusOpts = [['', '全部状态'], ['queued', '待发布'], ['processing', '发布中'], ['published', '已发布'], ['draft_saved', '已存草稿'], ['failed', '发布失败'], ['canceled', '已取消']]
      .map(([v, label]) => '<option value="' + v + '"' + (PUB_FILTER.status === v ? ' selected' : '') + '>' + label + '</option>').join('');

    const approvedHtml = articles.length ? articles.map((a) => {
      const curReview = (a.meta || {}).review || {};
      const canPub = !PUBLISH_DISABLED[a.platform];
      return '<div class="pub-approved" data-aid="' + a.id + '">' +
        '<div class="pub-approved-main">' +
          '<label class="art-select" title="' + (canPub ? '勾选后可批量生成发布任务' : '平台已停用，不可发布') + '"><input type="checkbox" class="pub-select-cb" data-aid="' + a.id + '"' + (PUB_SELECTED.has(a.id) ? ' checked' : '') + (canPub ? '' : ' disabled') + '> 选择</label>' +
          '<span class="plat-badge plat-' + esc(a.platform) + '">' + esc(a.platform_label) + '</span>' +
          '<span class="persona-chip">' + esc(a.persona_label) + '</span>' +
          '<b>' + esc(a.title) + '</b>' +
          '<span class="muted small">' + a.word_count + ' 字 · #' + a.id + (curReview.reviewer ? ' · 审核：' + esc(curReview.reviewer) : '') + '</span>' +
        '</div>' +
        '<button class="btn btn-primary btn-sm btn-create-pub" data-aid="' + a.id + '">生成发布任务</button>' +
      '</div>';
    }).join('') : '<div class="empty-card">暂无「审核通过」的文章。请先到 <a href="#/content">内容生产</a> 完成人工审核并通过，文章才可进入发布中心。</div>';

    const pipeline = ['① 发布前检查', '② 发布包组装', '③ 封面制作', '④ 浏览器发布子Agent（选平台技能）', '⑤ 人工确认发布', '⑥ 结果回填'];
    const pipelineHtml = pipeline.map((s, i) => (i ? '<span class="arr">→</span>' : '') + '<span class="pipe-node' + (i === 3 ? ' pipe-human' : '') + '">' + s + '</span>').join('');

    const qItems = (queue.queued || []).map((p, i) =>
      '<li><b>#' + (i + 1) + '</b> ' + pubBadge(p.status) + ' <span class="plat-badge plat-' + esc(p.platform) + '">' + esc(p.platform_label || p.platform) + '</span> 任务 #' + p.id + ' · 《' + esc((p.article_title || '').slice(0, 40)) + '》</li>').join('');
    const procItems = (queue.processing || []).map((p) =>
      '<li>' + pubBadge(p.status) + ' <span class="plat-badge plat-' + esc(p.platform) + '">' + esc(p.platform_label || p.platform) + '</span> 任务 #' + p.id + ' · 《' + esc((p.article_title || '').slice(0, 40)) + '》 · 执行者 ' + esc(p.worker || '—') + '</li>').join('');
    const queueHtml = (qItems || procItems)
      ? '<div class="queue-box"><div class="ai-block-title">排队中（' + ((queue.queued || []).length) + '）</div>' +
        (qItems ? '<ol class="queue-list">' + qItems + '</ol>' : '<div class="muted small">暂无</div>') +
        '<div class="ai-block-title" style="margin-top:8px">发布中（' + ((queue.processing || []).length) + '）</div>' +
        (procItems ? '<ul class="queue-list">' + procItems + '</ul>' : '<div class="muted small">暂无</div>') + '</div>'
      : '<div class="empty-card">队列为空。勾选审核通过的文章批量生成发布任务后，任务会按创建顺序排队。</div>';

    $('#app').innerHTML =
      '<header class="page-head">' +
        '<div><h1>发布中心 · 浏览器发布子Agent</h1>' +
        '<p class="muted">仅「人工审核通过」的文章可发布：发布主 Agent 编排（发布前检查 → 发布包组装 → 封面制作子Agent 生成参数快照封面 → 浏览器发布子Agent 自动选平台技能与操作计划）→ 本机 Chrome 浏览器子Agent 执行（原生上传封面/配图，草稿可续发）→ 人工确认公开发布 → 结果回填</p></div>' +
      '</header>' +
      '<section class="stats-grid">' +
        '<div class="stat"><div class="stat-num">' + (summary.total || 0) + '</div><div class="stat-label">发布任务总数</div></div>' +
        '<div class="stat"><div class="stat-num" style="color:#b45309">' + (summary.queued || 0) + '</div><div class="stat-label">待发布（等浏览器子Agent）</div></div>' +
        '<div class="stat"><div class="stat-num" style="color:#2563eb">' + (summary.processing || 0) + '</div><div class="stat-label">发布中</div></div>' +
        '<div class="stat"><div class="stat-num" style="color:#15803d">' + (summary.published || 0) + '</div><div class="stat-label">已发布</div></div>' +
        '<div class="stat"><div class="stat-num">' + (summary.draft_saved || 0) + '</div><div class="stat-label">已存草稿</div></div>' +
        '<div class="stat"><div class="stat-num" style="color:#b91c1c">' + (summary.failed || 0) + '</div><div class="stat-label">发布失败</div></div>' +
      '</section>' +
      '<section class="card studio">' +
        '<div class="cat-head"><h3>发布工作流（发布主 Agent 编排）</h3><span class="muted small">浏览器控制统一走 WorkBuddy 浏览器技能（Chrome 复用本机登录态）；对外发布前必须人工确认</span></div>' +
        '<div class="orch-pipeline">' + pipelineHtml + '</div>' +
        '<div class="muted small">技能库共 36 个技能（生成 23 + 发布 13）：发布子Agent 新增「封面制作子Agent」与「浏览器本地文件上传（系统文件对话框）」技能；平台入口：' +
          enabledPlatforms.map((p) => '<span class="tag-soft">' + esc(p.name) + '</span>').join(' ') + '</div>' +
        (disabledKeys.length ? '<div class="pub-disabled-note">渠道规则（已停用发布）：' + disabledKeys.map((k) => {
          const p = platforms.find((x) => x.key === k);
          return '<b>' + esc(p ? p.name : k) + '</b> — ' + esc(PUBLISH_DISABLED[k]);
        }).join('；') + '</div>' : '') +
      '</section>' +
      '<section>' +
        '<div class="section-head"><h2>可发布文章（人工审核通过）</h2><span class="muted small">共 ' + articles.length + ' 篇 · 已选 ' + PUB_SELECTED.size + ' 篇</span></div>' +
        '<div class="batch-review-bar">' +
          '<label class="batch-check"><input type="checkbox" id="chk-pub-select-all"> 全选可发布文章</label>' +
          '<span class="muted small" id="pub-batch-count">已选 ' + PUB_SELECTED.size + ' 篇</span>' +
          '<span class="muted small">· 每篇按原平台建任务（已停用平台不可选）</span>' +
          '<span class="grow"></span>' +
          '<button class="btn btn-primary btn-sm" id="btn-batch-pub">批量生成发布任务</button>' +
          '<button class="btn btn-sm" id="btn-copy-queue-prompt">复制队列执行指令</button>' +
        '</div>' +
        '<div class="card pub-approved-list">' + approvedHtml + '</div>' +
      '</section>' +
      '<section class="card" id="publish-queue-card">' +
        '<div class="cat-head"><h3>发布队列（FIFO · 同平台串行）</h3><span class="muted small">待发布 ' + (queue.total_queued || 0) + ' 个 · 发布中 ' + ((queue.processing || []).length) + ' 个' + (queue.cooldown_seconds ? ' · 同平台冷却 ' + queue.cooldown_seconds + 's' : '') + '</span></div>' +
        '<div class="row" style="align-items:center;margin-bottom:8px">' +
          '<button class="btn btn-primary btn-sm" id="btn-claim-next">领取下一个任务</button>' +
          '<span class="muted small grow">浏览器发布子Agent 每次领取 1 个：按创建时间 FIFO、同一平台串行；草稿（draft_saved）不进队列，按任务 id 续发</span>' +
        '</div>' +
        queueHtml +
      '</section>' +
      '<section>' +
        '<div class="section-head"><h2>发布任务列表</h2><span class="muted small">共 ' + tasks.length + ' 条' + (filtered.length !== tasks.length ? ' · 当前显示 ' + filtered.length + ' 条' : '') + '</span></div>' +
        '<div class="content-filters"><select id="pub-filter-status">' + statusOpts + '</select><span class="muted small">队列模式：POST /api/publish/queue/next 领取下一个；单任务：POST /api/publish/tasks/{id}/claim；结果回填：POST /api/publish/tasks/{id}/result</span></div>' +
        (filtered.length ? filtered.map((p, i) => publicationCard(p, i)).join('')
          : '<div class="empty-card">' + (tasks.length ? '当前筛选条件下没有发布任务。' : '还没有发布任务。在上方选择一篇「审核通过」的文章，点击「生成发布任务」→ 发布主Agent 生成发布包、浏览器技能与操作计划。') + '</div>') +
      '</section>';

    $$('.btn-create-pub', $('#app')).forEach((btn) => btn.addEventListener('click', () => {
      const a = articles.find((x) => x.id === Number(btn.dataset.aid));
      if (a) openPublishModal(a);
    }));
    $('#pub-filter-status').addEventListener('change', (e) => { PUB_FILTER.status = e.target.value; render(); });
    bindPublicationActions(tasks);
    syncPubSelection(articles);
    $$('.pub-select-cb', $('#app')).forEach((cb) => cb.addEventListener('change', () => {
      const id = Number(cb.dataset.aid);
      if (cb.checked) PUB_SELECTED.add(id); else PUB_SELECTED.delete(id);
      syncPubSelection(articles);
    }));
    const allPub = $('#chk-pub-select-all');
    if (allPub) allPub.addEventListener('change', () => {
      $$('.pub-select-cb', $('#app')).forEach((cb) => {
        if (cb.disabled) return;
        cb.checked = allPub.checked;
        const id = Number(cb.dataset.aid);
        if (allPub.checked) PUB_SELECTED.add(id); else PUB_SELECTED.delete(id);
      });
      syncPubSelection(articles);
    });
    const bPub = $('#btn-batch-pub');
    if (bPub) bPub.addEventListener('click', async () => {
      const ids = Array.from(PUB_SELECTED);
      if (!ids.length) return toast('请先勾选可发布文章', 'warn');
      if (!confirm('批量生成 ' + ids.length + ' 个发布任务？每篇按其原平台进入发布队列；不会自动对外发布，仍需浏览器子Agent 逐条执行并人工确认。')) return;
      const btn = bPub;
      btn.disabled = true; btn.textContent = '创建中…';
      try {
        const r = await api('/publish/tasks/batch', { method: 'POST', body: { article_ids: ids } });
        toast('批量发布任务：已创建 ' + r.created + ' / ' + r.total + (r.failed ? '，失败 ' + r.failed : ''), r.failed ? 'warn' : 'ok');
        PUB_SELECTED.clear();
        if (r.failed) showBatchResultModal('批量生成发布任务结果', r.tasks, 'article_id');
        render();
      } catch (e) { toast(e.message, 'err'); btn.disabled = false; btn.textContent = '批量生成发布任务'; }
    });
    const bNext = $('#btn-claim-next');
    if (bNext) bNext.addEventListener('click', async () => {
      try {
        const r = await api('/publish/queue/next', { method: 'POST', body: { worker: 'browser-queue-worker' } });
        if (!r.task) { toast(r.message || '队列中没有可领取的任务', 'warn'); render(); return; }
        toast('已领取任务 #' + r.task.id + '（' + r.task.platform_label + '），可在下方任务卡「复制给浏览器子Agent」');
        render();
      } catch (e) { toast(e.message, 'err'); }
    });
    const bQ = $('#btn-copy-queue-prompt');
    if (bQ) bQ.addEventListener('click', async () => {
      const base = location.origin;
      const prompt = [
        '你是 GEO「浏览器发布子Agent」。请先加载 workbuddy-browser-use 浏览器技能并遵守其安全规则，然后执行「发布队列」：',
        '1) 循环调用 POST ' + base + '/api/publish/queue/next  body: {"worker":"workbuddy-queue"}，每次领取 1 个任务；task 为 null 时结束；',
        '2) 按返回的 browser_skill / plan / package 在本机 Chrome（复用已登录会话）打开平台入口填写内容；',
        '3) 未登录请暂停让我本人登录，不得代填验证码；对外点击「发布」前必须向我展示平台/账号/标题/预检提醒并取得明确确认，未确认则保存草稿（draft_saved）；',
        '4) 完成后回填 POST ' + base + '/api/publish/tasks/{id}/result  body: {"status":"published|draft_saved|failed","url":"","post_id":"","note":"","worker":"workbuddy-queue"}；然后继续领取下一个任务，直到 task 为 null；',
        '5) 同一平台同时只允许 1 个发布中任务，队列会自动跳过该平台的其它任务、先领取其它平台；不要绕过队列并发发布同一平台。',
      ].join('\n');
      const ok = await copyText(prompt);
      toast(ok ? '已复制发布队列执行指令' : '复制失败', ok ? 'ok' : 'err');
    });
  }

  /* ---------------- 效果监测（模块七：GEO 效果监测与反馈优化） ---------------- */
  function effPct(v) {
    if (v === null || v === undefined) return '—';
    return (Math.round(v * 1000) / 10).toFixed(1) + '%';
  }
  function effDeltaPp(d) {
    if (d === null || d === undefined) return '—';
    const v = Math.round(d * 1000) / 10;
    return '<span class="' + (v > 0 ? 'delta-up' : (v < 0 ? 'delta-down' : 'muted')) + '">' + (v > 0 ? '+' : '') + v.toFixed(1) + 'pp</span>';
  }

  async function viewEffect() {
    const prods = await api('/products');
    if (!prods.length) {
      $('#app').innerHTML = '<header class="page-head"><div><h1>效果监测 · GEO 闭环</h1>' +
        '<p class="muted">商品信息采集 → 知识库核验 → 问题挖掘 → AI 基线 → 竞品/引用/缺口 → 策略 → 生成 → 事实核验 → 审核 → 发布 → 收录监测 → AI 复测 → 前后对比</p></div></header>' +
        '<div class="empty-card">还没有商品。请先到「商品知识库」创建商品并完成采集/核验。</div>';
      return;
    }
    if (!EFFECT_FILTER.productId || !prods.some((p) => String(p.id) === String(EFFECT_FILTER.productId))) {
      EFFECT_FILTER.productId = String(prods[0].id);
      EFFECT_FILTER.engine = ''; EFFECT_FILTER.questionId = ''; EFFECT_FILTER.channel = ''; EFFECT_FILTER.publicationId = '';
    }
    const qs = new URLSearchParams();
    qs.set('product_id', EFFECT_FILTER.productId);
    ['engine', 'questionId', 'channel', 'dateFrom', 'dateTo', 'publicationId'].forEach((k) => {
      if (EFFECT_FILTER[k]) {
        const map = { questionId: 'question_id', dateFrom: 'date_from', dateTo: 'date_to', publicationId: 'publication_id' };
        qs.set(map[k] || k, EFFECT_FILTER[k]);
      }
    });
    const data = await api('/effect/overview?' + qs.toString());
    EFFECT_DATA = data;
    const av = data.available || {};
    const prodOpts = prods.map((p) => '<option value="' + p.id + '"' + (String(p.id) === String(EFFECT_FILTER.productId) ? ' selected' : '') + '>#' + p.id + ' ' + esc(p.name) + '</option>').join('');
    const engOpts = '<option value="">全部 AI 平台</option>' + (av.engines || []).map((e) => '<option value="' + esc(e) + '"' + (EFFECT_FILTER.engine === e ? ' selected' : '') + '>' + esc(e) + '</option>').join('');
    const qOpts = '<option value="">全部问题</option>' + (av.questions || []).map((q) => '<option value="' + q.id + '"' + (String(EFFECT_FILTER.questionId) === String(q.id) ? ' selected' : '') + '>#' + q.id + ' [' + esc(q.intent) + (q.intent_dimension_label ? '/' + esc(q.intent_dimension_label) : '') + '] ' + esc(q.question.slice(0, 26)) + '</option>').join('');
    const chOpts = '<option value="">全部渠道</option>' + (av.channels || []).map((c) => '<option value="' + esc(c.key) + '"' + (EFFECT_FILTER.channel === c.key ? ' selected' : '') + '>' + esc(c.name) + '</option>').join('');
    const pubOpts = '<option value="">按发布时间自动切分</option>' + (av.publications || []).map((p) => '<option value="' + p.id + '"' + (String(EFFECT_FILTER.publicationId) === String(p.id) ? ' selected' : '') + '>#' + p.id + ' ' + esc(p.platform_label || p.platform) + ' · ' + esc(p.status) + '</option>').join('');

    const prep = data.baseline || {}, post = data.post || {}, comp = data.comparison || {};
    const meas = data.measurement || {};
    const mcomp = meas.comparison || {};
    const cov = data.coverage || {};
    const bd = data.dimension_breakdown || {};
    const bdBy = bd.by_dimension || {};
    const bdBase = bdBy.baseline || {}, bdPost = bdBy.post || {}, bdCmp = bdBy.comparison || {};
    const qCounts = bd.question_counts || {};
    const sov = data.sov || {};
    const traffic = data.ai_traffic || {};
    const ciLine = (agg, k) => {
      const c = ((agg || {}).ci95 || {})[k];
      return (c && c[0] !== null && c[0] !== undefined) ? '<div class="muted small">95%CI ' + effPct(c[0]) + '–' + effPct(c[1]) + '</div>' : '';
    };
    const covRows = (cov.by_platform || []).map((x) =>
      '<tr><td>' + esc(x.platform_label || x.platform) + '</td><td>' + esc(String(x.published || 0)) + '</td><td>' + esc(String(x.indexed || 0)) + '</td><td>' + esc(String(x.cited || 0)) + '</td></tr>').join('');
    const covSourceRows = (cov.by_source_type || []).map((x) =>
      '<tr><td>' + esc(x.source_type === 'owned' ? '自有/官方' : (x.source_type === 'third_party' ? '第三方' : (x.source_type === 'ugc' ? 'UGC/平台' : x.source_type))) + '</td><td>' + esc(String(x.published || 0)) + '</td><td>' + esc(String(x.indexed || 0)) + '</td><td>' + esc(String(x.cited || 0)) + '</td><td>' + effPct(x.index_rate) + '</td><td>' + effPct(x.citation_rate) + '</td></tr>').join('');
    const dimLabelMap = {}; INTENT_DIMENSIONS.forEach(([k, l]) => { dimLabelMap[k] = l; }); dimLabelMap.unknown = '未匹配';
    const dimRows = INTENT_DIMENSIONS.map(([k]) => k).concat(['unknown']).map((k) => {
      const b = bdBase[k] || {}, p2 = bdPost[k] || {}, cmp = bdCmp[k] || {};
      if (!(bdBase[k] || bdPost[k] || cmp.baseline || qCounts[k])) return '';
      const bUse = cmp.baseline || b, pUse = cmp.post || p2;
      const d = cmp.delta || {};
      return '<tr><td><b>' + esc(dimLabelMap[k] || k) + '</b></td><td>' + esc(String(qCounts[k] || 0)) + '</td>' +
        '<td>' + esc(String((cmp.sample_size || {}).baseline !== undefined ? cmp.sample_size.baseline : b.sample_size || 0)) + '</td>' +
        '<td>' + esc(String((cmp.sample_size || {}).post !== undefined ? cmp.sample_size.post : p2.sample_size || 0)) + '</td>' +
        '<td>' + effPct((bUse.rates || {}).model_mention_rate) + ' → ' + effPct((pUse.rates || {}).model_mention_rate) + ' ' + (cmp.delta ? effDeltaPp(d.model_mention_rate) : '—') + '</td>' +
        '<td>' + effPct((bUse.rates || {}).positive_rate) + ' → ' + effPct((pUse.rates || {}).positive_rate) + ' ' + (cmp.delta ? effDeltaPp(d.positive_rate) : '—') + '</td>' +
        '<td>' + effPct((bUse.rates || {}).content_citation_rate) + ' → ' + effPct((pUse.rates || {}).content_citation_rate) + ' ' + (cmp.delta ? effDeltaPp(d.content_citation_rate) : '—') + '</td></tr>';
    }).join('');
    const use = comp.available ? comp.post : post, baseUse = comp.available ? comp.baseline : prep;
    const defs = data.metric_definitions || [];
    const cards = defs.map((d) => {
      const pv = (use.rates || {})[d.key], bv = (baseUse.rates || {})[d.key];
      const dv = (comp.available && comp.delta) ? comp.delta[d.key] : null;
      let extraN = '';
      if (d.key === 'param_accuracy') extraN = '参数陈述 ' + esc(String((use.param_claims_total || 0))) + ' 条';
      else extraN = 'n=' + esc(String(use.sample_size || 0));
      return '<div class="stat effect-stat" title="' + esc(d.formula) + '">' +
        '<div class="stat-label">' + esc(d.label) + '</div>' +
        '<div class="stat-num">' + effPct(pv) + '</div>' +
        '<div class="muted small">基线 ' + effPct(bv) + ' · ' + (comp.available ? effDeltaPp(dv) : '—') + '</div>' +
        '<div class="muted small">' + extraN + '</div></div>';
    }).join('');

    const compRows = defs.map((d) => {
      const b = comp.available ? comp.baseline : prep, p2 = comp.available ? comp.post : post;
      const extra = (k) => k === 'param_accuracy'
        ? ('参数陈述 ' + esc(String(p2.param_claims_total || 0)) + ' 条')
        : ('n=' + esc(String(p2.sample_size || 0)));
      return '<tr><td><b>' + esc(d.label) + '</b></td>' +
        '<td class="small muted">' + esc(d.formula) + '<br>' + esc(d.n_field) + '</td>' +
        '<td>' + effPct((b.rates || {})[d.key]) + '<div class="muted small">' + (d.key === 'param_accuracy' ? ('参数陈述 ' + esc(String(b.param_claims_total || 0)) + ' 条') : ('n=' + esc(String(b.sample_size || 0)))) + '</div>' + ciLine(b, d.key) + '</td>' +
        '<td>' + effPct((p2.rates || {})[d.key]) + '<div class="muted small">' + extra(d.key) + '</div>' + ciLine(p2, d.key) + '</td>' +
        '<td>' + (comp.available ? effDeltaPp((comp.delta || {})[d.key]) : '—') + '</td></tr>';
    }).join('');

    const trendRows = (data.trend || []).map((t) => {
      const m = t.metrics || {};
      const yn = (v) => v ? '✓' : '—';
      return '<tr><td class="small">' + fmtTime(t.created_at) + '</td>' +
        '<td><span class="tag-soft">' + (t.phase === 'post' ? '发布后' : '基线') + '</span></td>' +
        '<td>' + esc(t.engine) + '</td>' +
        '<td>' + esc(t.intent_dimension_label || t.intent_dimension || '—') + '</td>' +
        '<td>第 ' + esc(String(t.sample_index || 1)) + ' 次</td>' +
        '<td class="small">' + esc(t.question) + '</td>' +
        '<td>' + yn(m.brand_mentioned) + '</td><td>' + yn(m.model_mentioned) + '</td>' +
        '<td>' + yn(m.positive_recommendation) + '</td><td>' + yn(m.negative_mentioned) + '</td>' +
        '<td>' + yn(m.first_recommendation) + '</td><td>' + yn(m.official_cited) + '</td>' +
        '<td>' + yn(m.content_cited) + '</td>' +
        '<td>' + (t.param_accuracy === null || t.param_accuracy === undefined ? '—' : (Math.round(t.param_accuracy * 1000) / 10) + '%') +
          ' <span class="muted small">' + esc(String(m.param_claims_correct || 0)) + '/' + esc(String(m.param_claims_total || 0)) + '</span></td></tr>';
    }).join('');

    $('#app').innerHTML =
      '<header class="page-head">' +
        '<div><h1>效果监测 · GEO 闭环反馈</h1>' +
        '<p class="muted">使用相同问题集做发布前后对比：基线 → 发布 → 收录监测 → AI 复测 → 对比 → 下一轮优化；每个指标都标注计算公式与有效样本量</p></div>' +
        '<button class="btn" id="btn-eff-refresh">刷新</button>' +
      '</header>' +
      '<section class="card">' +
        '<div class="effect-filters">' +
          '<label>商品<select id="eff-product">' + prodOpts + '</select></label>' +
          '<label>AI 平台<select id="eff-engine">' + engOpts + '</select></label>' +
          '<label>消费者问题<select id="eff-question">' + qOpts + '</select></label>' +
          '<label>渠道<select id="eff-channel">' + chOpts + '</select></label>' +
          '<label>发布任务<select id="eff-pub">' + pubOpts + '</select></label>' +
          '<label>发布时间从<input type="date" id="eff-from" value="' + esc(EFFECT_FILTER.dateFrom) + '"></label>' +
          '<label>至<input type="date" id="eff-to" value="' + esc(EFFECT_FILTER.dateTo) + '"></label>' +
          '<button class="btn btn-primary" id="eff-query">查询</button>' +
          '<button class="btn" id="eff-reset">重置</button>' +
        '</div>' +
        '<div class="muted small">当前切分时点（发布时刻）：' + esc(data.cutoff ? fmtTime(data.cutoff) : '—') +
          ' · 基线样本 ' + esc(String(prep.sample_size || 0)) + ' 条 / 发布后样本 ' + esc(String(post.sample_size || 0)) + ' 条' +
          (comp.available ? ' · 同问题集交集 ' + esc(String(comp.matched_question_count)) + ' 个（基线 ' + esc(String((comp.baseline || {}).sample_size || 0)) + ' / 发布后 ' + esc(String((comp.post || {}).sample_size || 0)) + '）' : '') +
        '</div>' +
      '</section>' +
      '<section class="card">' +
        '<div class="cat-head"><h3>采样充分性（重复采样）</h3><span class="muted small">GEO 回答非确定性：建议每引擎 × 每问题 × 每阶段 ≥ ' + esc(String(meas.min_repeats || 3)) + ' 次重复采样</span></div>' +
        '<div class="muted small">基线每引擎样本：' + fmtCounts(meas.baseline_by_engine) + ' · 发布后每引擎样本：' + fmtCounts(meas.post_by_engine) + '</div>' +
        (mcomp.warning
          ? '<div class="art-warn" style="margin-top:8px"><div class="art-warn-title">⚠ ' + esc(mcomp.warning) + '</div></div>'
          : '<div class="art-ok-line" style="margin-top:8px">✓ 配对样本重复采样达标（每引擎每阶段 ≥' + esc(String(meas.min_repeats || 3)) + ' 次）</div>') +
      '</section>' +
      '<section class="stats-grid effect-rates">' + cards + '</section>' +
      '<section class="card">' +
        '<div class="cat-head"><h3>发布前后对比（' + (comp.available ? '同一问题集交集 · ' + esc(String(comp.matched_question_count)) + ' 个问题' : '尚未形成同问题集配对，以下为当前筛选下全部样本') + '）</h3>' +
          '<span class="muted small">' + esc(comp.available ? (comp.note || '') : (comp.reason || '')) + '</span></div>' +
        '<div class="tbl-wrap"><table class="tbl effect-tbl"><thead><tr>' +
          '<th style="width:130px">指标</th><th>计算公式 / 有效样本说明</th><th>发布前（基线）</th><th>发布后</th><th>变化</th>' +
        '</tr></thead><tbody>' + compRows + '</tbody></table></div>' +
      '</section>' +
      '<section class="card">' +
        '<div class="cat-head"><h3>有效覆盖（发布 → 收录 → 被 AI 引用）</h3><span class="muted small">' + esc(cov.note || '') + '</span></div>' +
        '<div class="stats-grid">' +
          '<div class="stat"><div class="stat-num">' + esc(String(cov.published_count || 0)) + '</div><div class="stat-label">已发布有链接 URL</div></div>' +
          '<div class="stat"><div class="stat-num">' + esc(String(cov.indexed_count || 0)) + '</div><div class="stat-label">已收录 URL（收录率 ' + effPct(cov.index_rate) + '）</div></div>' +
          '<div class="stat"><div class="stat-num">' + esc(String(cov.cited_count || 0)) + '</div><div class="stat-label">被 AI 引用 URL（引用率 ' + effPct(cov.citation_rate) + '）</div></div>' +
        '</div>' +
        (covRows ? '<div class="tbl-wrap" style="margin-top:8px"><table class="tbl"><thead><tr><th>平台</th><th>已发布 URL</th><th>已收录</th><th>被 AI 引用</th></tr></thead><tbody>' + covRows + '</tbody></table></div>'
          : '<div class="empty-card">暂无已发布链接。先在发布中心完成发布并回填链接；收录状态请在下方「收录监测」录入。</div>') +
        (covSourceRows ? '<div class="tbl-wrap" style="margin-top:8px"><table class="tbl"><thead><tr><th>来源类型</th><th>已发布 URL</th><th>已收录</th><th>被 AI 引用</th><th>收录率</th><th>引用率</th></tr></thead><tbody>' + covSourceRows + '</tbody></table></div>' : '') +
      '</section>' +
      '<section class="card">' +
        '<div class="cat-head"><h3>按五维意图词拆分</h3><span class="muted small">' + esc(bd.note || '') + '</span></div>' +
        (dimRows ? '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>意图维度</th><th>问题数</th><th>基线 n</th><th>发布后 n</th><th>型号提及 基线→发布后</th><th>正向推荐 基线→发布后</th><th>我方内容引用 基线→发布后</th></tr></thead><tbody>' + dimRows + '</tbody></table></div>'
          : '<div class="empty-card">暂无五维拆分样本；请确保问题带五维分类并录入 AI 复测。</div>') +
      '</section>' +
      (function () {
        const b = sov.baseline || {}, p2 = sov.post || {}, c = sov.comparison || null;
        const delta = (c && c.delta !== null && c.delta !== undefined) ? ((c.delta > 0 ? '+' : '') + (Math.round(c.delta * 1000) / 10).toFixed(1) + 'pp') : '—';
        const comps = (p2.competitors_top || []).slice(0, 6).map((x) => esc(x.name) + ' ' + x.count).join(' / ') || '—';
        return '<section class="card">' +
          '<div class="cat-head"><h3>竞争声量 SOV</h3><span class="muted small">目标品牌提及 ÷（目标品牌提及 + 竞品品牌出现次数）· 基线 ' + effPct(b.sov) + ' / 发布后 ' + effPct(p2.sov) + ' / 变化 ' + esc(delta) + '</span></div>' +
          '<div class="muted small">基线：目标 ' + esc(String(b.target_mentions || 0)) + ' 次，竞品 ' + esc(String(b.competitor_mentions || 0)) + ' 次；发布后：目标 ' + esc(String(p2.target_mentions || 0)) + ' 次，竞品 ' + esc(String(p2.competitor_mentions || 0)) + ' 次</div>' +
          '<div class="muted small" style="margin-top:4px">发布后出现的竞品：' + comps + '</div></section>';
      })() +
      (function () {
        const t = traffic.totals || {};
        const tRows = (traffic.records || []).slice().reverse().map((r) =>
          '<tr><td>' + esc(r.traffic_date) + '</td><td>' + esc(r.engine) + '</td><td>' + esc(String(r.visits)) + '</td><td>' + esc(String(r.leads)) + '</td><td>' + esc(String(r.orders)) + '</td><td>' + esc(String(r.revenue)) + '</td><td class="small">' + esc(r.note || '') + ' <button class="btn btn-sm btn-del-traffic" data-id="' + r.id + '">删除</button></td></tr>').join('');
        const engineOpts = ['豆包', 'DeepSeek', 'Kimi', '腾讯元宝', '文小言', 'ChatGPT', 'Perplexity', 'Google', 'Bing', '其他'].map((e) => '<option>' + e + '</option>').join('');
        return '<section class="card"><div class="cat-head"><h3>AI 流量 / 转化归因</h3><span class="muted small">录入来自 AI 引擎的访问/线索/订单（GA4、服务器日志或客服登记）· 访问 ' + esc(String(t.visits || 0)) + ' · 线索 ' + esc(String(t.leads || 0)) + ' · 订单 ' + esc(String(t.orders || 0)) + ' · 收入 ' + esc(String(t.revenue || 0)) + ' · 线索率 ' + effPct(t.lead_rate) + ' · 线索→订单 ' + effPct(t.order_rate) + '</span></div>' +
          '<div class="ev-add" style="margin-top:8px">' +
            '<input type="date" id="traffic-date"><select id="traffic-engine">' + engineOpts + '</select>' +
            '<input id="traffic-visits" type="number" min="0" placeholder="访问"><input id="traffic-leads" type="number" min="0" placeholder="线索"><input id="traffic-orders" type="number" min="0" placeholder="订单"><input id="traffic-revenue" type="number" min="0" step="0.01" placeholder="收入">' +
            '<input id="traffic-note" placeholder="备注"><button class="btn btn-sm btn-primary" id="btn-add-traffic">添加 AI 流量记录</button>' +
          '</div>' +
          (tRows ? '<div class="tbl-wrap" style="margin-top:8px"><table class="tbl"><thead><tr><th>日期</th><th>引擎</th><th>访问</th><th>线索</th><th>订单</th><th>收入</th><th>备注/操作</th></tr></thead><tbody>' + tRows + '</tbody></table></div>' : '<div class="muted small" style="margin-top:8px">暂无 AI 流量记录</div>') +
        '</section>';
      })() +
      '<section class="card">' +
        '<div class="cat-head"><h3>收录监测 · 渠道内容收录情况</h3><span class="muted small">用于平台推荐信号（收录/未收录）与闭环反馈</span></div>' +
        '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>检查时间</th><th>渠道</th><th>链接</th><th>收录状态</th><th>监测引擎</th><th>备注</th></tr></thead><tbody id="eff-monitor-body"><tr><td colspan="6" class="muted small">加载中…</td></tr></tbody></table></div>' +
        '<div class="ev-add" style="margin-top:8px">' +
          '<select id="eff-mon-channel"><option value="zhihu">知乎</option><option value="smzdm">什么值得买</option><option value="toutiao">今日头条</option><option value="douyin">抖音</option><option value="bilibili">B站</option><option value="wechat">微信公众号</option></select>' +
          '<input id="eff-mon-url" placeholder="已发布内容链接（可选）">' +
          '<select id="eff-mon-status"><option value="indexed">已收录</option><option value="not_indexed">未收录</option><option value="pending">待确认</option><option value="unknown">未知</option></select>' +
          '<input id="eff-mon-engine" placeholder="监测引擎（如 百度）">' +
          '<input id="eff-mon-note" placeholder="备注">' +
          '<button class="btn btn-sm btn-primary" id="btn-mon-add">添加收录记录</button>' +
        '</div>' +
      '</section>' +
      '<section class="card">' +
        '<div class="cat-head"><h3>站点 / 官方页 GEO 就绪度审计</h3><span class="muted small">只读检查：官网/官方参数页是否向 AI 爬虫开放、是否有 llms.txt / JSON-LD / 可提取正文（需公网可访问 URL）</span></div>' +
        '<div class="row" style="align-items:center;gap:8px">' +
          '<input id="site-audit-url" class="grow" placeholder="https://品牌官网/商品参数页（公网可访问）">' +
          '<button class="btn btn-primary" id="btn-site-audit">开始审计</button>' +
        '</div>' +
        '<div id="site-audit-result" class="muted small" style="margin-top:8px">尚未审计。官网/官方参数页是 AI 最容易引用的自有信源，建议优先审计并补齐 robots、llms.txt、JSON-LD 与可提取正文。</div>' +
      '</section>' +
      '<section class="card">' +
        '<div class="cat-head"><h3>AI 复测趋势（发布前基线 → 发布后复测）</h3><span class="muted small">共 ' + (data.trend || []).length + ' 条分析记录</span></div>' +
        (trendRows ? '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>时间</th><th>阶段</th><th>AI 平台</th><th>五维</th><th>采样</th><th>问题</th><th>品牌提及</th><th>型号提及</th><th>正向</th><th>负面</th><th>首位</th><th>官方引用</th><th>我方内容引用</th><th>参数准确率</th></tr></thead><tbody>' + trendRows + '</tbody></table></div>'
          : '<div class="empty-card">暂无 AI 分析记录。请先到「AI 推荐分析」录入基线回答与发布后复测回答（相同问题集），系统会自动对比。</div>') +
      '</section>';

    const rerender = () => render();
    $('#btn-eff-refresh').addEventListener('click', rerender);
    $('#eff-query').addEventListener('click', () => {
      EFFECT_FILTER.productId = $('#eff-product').value;
      EFFECT_FILTER.engine = $('#eff-engine').value;
      EFFECT_FILTER.questionId = $('#eff-question').value;
      EFFECT_FILTER.channel = $('#eff-channel').value;
      EFFECT_FILTER.publicationId = $('#eff-pub').value;
      EFFECT_FILTER.dateFrom = $('#eff-from').value;
      EFFECT_FILTER.dateTo = $('#eff-to').value;
      rerender();
    });
    $('#eff-product').addEventListener('change', (e) => {
      EFFECT_FILTER.productId = e.target.value; EFFECT_FILTER.engine = ''; EFFECT_FILTER.questionId = '';
      EFFECT_FILTER.channel = ''; EFFECT_FILTER.publicationId = ''; EFFECT_FILTER.dateFrom = ''; EFFECT_FILTER.dateTo = '';
      rerender();
    });
    $('#eff-reset').addEventListener('click', () => {
      EFFECT_FILTER.engine = ''; EFFECT_FILTER.questionId = ''; EFFECT_FILTER.channel = '';
      EFFECT_FILTER.publicationId = ''; EFFECT_FILTER.dateFrom = ''; EFFECT_FILTER.dateTo = '';
      rerender();
    });

    // 收录监测记录
    try {
      const mons = await api('/effect/monitor?product_id=' + encodeURIComponent(EFFECT_FILTER.productId));
      const body = $('#eff-monitor-body');
      if (body) {
        body.innerHTML = mons.length ? mons.map((m) =>
          '<tr><td class="small">' + fmtTime(m.checked_at) + '</td><td>' + esc(m.channel) + '</td>' +
          '<td class="small">' + (m.url ? '<a href="' + esc(m.url) + '" target="_blank" rel="noopener">' + esc(m.url.slice(0, 50)) + '</a>' : '—') + '</td>' +
          '<td>' + esc(m.index_status) + '</td><td>' + esc(m.engine || '—') + '</td><td class="small">' + esc(m.note || '') +
          ' <button class="btn btn-sm btn-del-mon" data-id="' + m.id + '">删除</button></td></tr>').join('')
          : '<tr><td colspan="6" class="muted small">暂无收录监测记录</td></tr>';
        $$('.btn-del-mon', body).forEach((b) => b.addEventListener('click', async () => {
          try { await api('/effect/monitor/' + b.dataset.id, { method: 'DELETE' }); toast('已删除'); rerender(); }
          catch (e) { toast(e.message, 'err'); }
        }));
      }
    } catch (e) { /* ignore */ }
    $('#btn-mon-add').addEventListener('click', async () => {
      try {
        await api('/effect/monitor', { method: 'POST', body: {
          product_id: Number(EFFECT_FILTER.productId),
          channel: $('#eff-mon-channel').value,
          url: ($('#eff-mon-url').value || '').trim(),
          index_status: $('#eff-mon-status').value,
          engine: ($('#eff-mon-engine').value || '').trim(),
          note: ($('#eff-mon-note').value || '').trim(),
        } });
        toast('已添加收录监测记录');
        rerender();
      } catch (e) { toast(e.message, 'err'); }
    });
    const bAudit = $('#btn-site-audit');
    if (bAudit) bAudit.addEventListener('click', async () => {
      const url = (($('#site-audit-url') && $('#site-audit-url').value) || '').trim();
      if (!url) return toast('请输入要审计的 URL（如官网商品参数页）', 'warn');
      const box = $('#site-audit-result');
      const btn = bAudit;
      btn.disabled = true; btn.textContent = '审计中…';
      if (box) box.innerHTML = '审计中…（抓取页面 + robots.txt + llms.txt + sitemap）';
      try {
        const r = await api('/geo/site-audit', { method: 'POST', body: { url: url } });
        if (box) box.innerHTML = renderSiteAudit(r);
      } catch (e) {
        if (box) box.innerHTML = '<span class="art-warn-flag">审计失败：' + esc(e.message) + '</span>';
      } finally { btn.disabled = false; btn.textContent = '开始审计'; }
    });
    const bTraffic = $('#btn-add-traffic');
    if (bTraffic) bTraffic.addEventListener('click', async () => {
      try {
        await api('/ai-traffic', { method: 'POST', body: {
          product_id: Number(EFFECT_FILTER.productId),
          engine: $('#traffic-engine').value,
          traffic_date: ($('#traffic-date').value || ''),
          visits: Number($('#traffic-visits').value || 0),
          leads: Number($('#traffic-leads').value || 0),
          orders: Number($('#traffic-orders').value || 0),
          revenue: Number($('#traffic-revenue').value || 0),
          note: ($('#traffic-note').value || '').trim(),
        } });
        toast('已添加 AI 流量记录'); rerender();
      } catch (e) { toast(e.message, 'err'); }
    });
    $$('.btn-del-traffic', $('#app')).forEach((b) => b.addEventListener('click', async () => {
      try { await api('/ai-traffic/' + b.dataset.id, { method: 'DELETE' }); toast('已删除'); rerender(); }
      catch (e) { toast(e.message, 'err'); }
    }));
  }

  /* ---------------- 信源库（v0.8） ---------------- */
  async function viewSources() {
    const prods = await api('/products');
    if (!prods.length) {
      $('#app').innerHTML = '<header class="page-head"><div><h1>信源库 · 自有/第三方/UGC</h1>' +
        '<p class="muted">按「自有官方页 → 第三方权威源 → UGC 平台」管理信源；生成官方页修复包、从 AI 引用发现候选</p></div></header>' +
        '<div class="empty-card">还没有商品。请先到「商品知识库」创建商品。</div>';
      return;
    }
    if (!SOURCE_PRODUCT || !prods.some((p) => String(p.id) === String(SOURCE_PRODUCT))) SOURCE_PRODUCT = String(prods[0].id);
    const data = await api('/products/' + SOURCE_PRODUCT + '/sources');
    const sources = data.sources || [];
    const summary = data.summary || {};
    const byType = summary.by_type || {};
    const byStatus = summary.by_status || {};
    const prodOpts = prods.map((p) => '<option value="' + p.id + '"' + (String(p.id) === String(SOURCE_PRODUCT) ? ' selected' : '') + '>#' + p.id + ' ' + esc(p.name) + '</option>').join('');
    const typeOpts = SOURCE_TYPES.map(([k, l]) => '<option value="' + k + '">' + esc(l) + '</option>').join('');
    const kindOpts = SOURCE_KINDS.map(([k, l]) => '<option value="' + k + '">' + esc(l) + '</option>').join('');
    const sourceRows = sources.length ? sources.map((s) => {
      const statusOpts = SOURCE_STATUSES.map(([k, l]) => '<option value="' + k + '"' + (s.status === k ? ' selected' : '') + '>' + esc(l) + '</option>').join('');
      return '<tr data-sid="' + s.id + '">' +
        '<td><span class="tag-soft">' + esc(s.source_type_label || s.source_type) + '</span><div class="muted small">' + esc(s.source_kind_label || s.source_kind) + '</div></td>' +
        '<td>' + (s.url ? '<a href="' + esc(s.url) + '" target="_blank" rel="noopener">' + esc(s.name || s.url) + '</a>' : esc(s.name || '—')) + (s.domain ? '<div class="muted small">' + esc(s.domain) + '</div>' : '') + '</td>' +
        '<td>' + esc(s.platform || '—') + '</td>' +
        '<td><select class="src-status" data-id="' + s.id + '">' + statusOpts + '</select></td>' +
        '<td>' + esc(String(s.cited_count || 0)) + '</td>' +
        '<td>' + esc(s.index_status || 'unmonitored') + '</td>' +
        '<td class="small muted">' + esc((s.notes || '').slice(0, 80)) + ' <button class="btn btn-sm btn-del-source" data-id="' + s.id + '">删除</button></td></tr>';
    }).join('') : '<tr><td colspan="7" class="muted small">还没有信源。可手动添加，或点「从 AI 引用生成候选」。</td></tr>';
    $('#app').innerHTML =
      '<header class="page-head"><div><h1>信源库 · 自有/第三方/UGC 信源结构</h1>' +
      '<p class="muted">按「自有官方页 → 第三方权威源 → UGC 平台」管理信源台账；生成官方页修复包、从 AI 引用发现候选、跟踪发布/收录/被 AI 引用状态</p></div></header>' +
      '<section class="stats-grid">' +
        '<div class="stat"><div class="stat-num">' + (data.total || 0) + '</div><div class="stat-label">信源总数</div></div>' +
        '<div class="stat"><div class="stat-num">' + (byType.owned || 0) + '</div><div class="stat-label">自有/官方</div></div>' +
        '<div class="stat"><div class="stat-num">' + (byType.third_party || 0) + '</div><div class="stat-label">第三方</div></div>' +
        '<div class="stat"><div class="stat-num">' + (byType.ugc || 0) + '</div><div class="stat-label">UGC/平台</div></div>' +
        '<div class="stat"><div class="stat-num">' + ((byStatus.cited || 0) + (byStatus.published || 0) + (byStatus.indexed || 0)) + '</div><div class="stat-label">已发布/收录/被引</div></div>' +
      '</section>' +
      '<section class="card">' +
        '<div class="cat-head"><h3>选择商品 &amp; 信源操作</h3><span class="muted small">修复包只使用商品知识库已核验事实，不自动改官网；信源状态需人工维护</span></div>' +
        '<div class="row" style="align-items:center;flex-wrap:wrap;gap:8px">' +
          '<select id="src-product" class="grow">' + prodOpts + '</select>' +
          '<input id="src-fixpack-url" class="grow" placeholder="官方商品页 URL（可选；留空用知识库来源/占位域名）">' +
          '<button class="btn btn-primary btn-sm" id="btn-fixpack">生成官方页修复包</button>' +
          '<button class="btn btn-sm" id="btn-discover-sources">从 AI 引用生成候选</button>' +
        '</div>' +
        '<div class="row" style="flex-wrap:wrap;gap:8px;margin-top:10px">' +
          '<select id="src-new-type">' + typeOpts + '</select>' +
          '<select id="src-new-kind">' + kindOpts + '</select>' +
          '<input id="src-new-name" placeholder="信源名称（如 官网参数页 / 某某评测）">' +
          '<input id="src-new-url" class="grow" placeholder="https://…">' +
          '<input id="src-new-platform" placeholder="平台（如 zhihu/media）" style="width:150px">' +
          '<input id="src-new-notes" class="grow" placeholder="备注">' +
          '<button class="btn btn-sm btn-primary" id="btn-add-source">添加信源</button>' +
        '</div>' +
      '</section>' +
      '<section class="card">' +
        '<div class="cat-head"><h3>信源台账</h3><span class="muted small">共 ' + sources.length + ' 条 · 引用次数来自 AI 分析 citations 匹配 · 收录状态取自收录监测</span></div>' +
        '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>类型</th><th>名称/链接</th><th>平台</th><th>状态</th><th>AI 引用次数</th><th>收录</th><th>备注/操作</th></tr></thead><tbody>' + sourceRows + '</tbody></table></div>' +
      '</section>';
    $('#src-product').addEventListener('change', (e) => { SOURCE_PRODUCT = e.target.value; render(); });
    $('#btn-add-source').addEventListener('click', async () => {
      const url = ($('#src-new-url').value || '').trim();
      const name = ($('#src-new-name').value || '').trim();
      if (!url && !name) return toast('至少填写名称或 URL', 'warn');
      try {
        await api('/products/' + SOURCE_PRODUCT + '/sources', { method: 'POST', body: {
          source_type: $('#src-new-type').value, source_kind: $('#src-new-kind').value,
          name: name, url: url, platform: ($('#src-new-platform').value || '').trim(),
          notes: ($('#src-new-notes').value || '').trim(), status: 'planned',
        } });
        toast('已添加信源'); render();
      } catch (e) { toast(e.message, 'err'); }
    });
    $('#btn-discover-sources').addEventListener('click', async () => {
      try {
        const r = await api('/products/' + SOURCE_PRODUCT + '/sources/discover-from-citations', { method: 'POST', body: {} });
        toast('AI 引用候选：新增 ' + r.created + ' 个' + (r.skipped ? '，跳过 ' + r.skipped + ' 个' : ''), 'ok'); render();
      } catch (e) { toast(e.message, 'err'); }
    });
    $('#btn-fixpack').addEventListener('click', async () => {
      try {
        const r = await api('/products/' + SOURCE_PRODUCT + '/sources/official-fixpack', { method: 'POST', body: { url: ($('#src-fixpack-url').value || '').trim() } });
        showFixpack(r);
      } catch (e) { toast(e.message, 'err'); }
    });
    $$('.src-status', $('#app')).forEach((sel) => sel.addEventListener('change', async () => {
      try { await api('/sources/' + sel.dataset.id, { method: 'PATCH', body: { status: sel.value } }); toast('信源状态已更新'); render(); }
      catch (e) { toast(e.message, 'err'); }
    }));
    $$('.btn-del-source', $('#app')).forEach((btn) => btn.addEventListener('click', async () => {
      if (!confirm('删除信源 #' + btn.dataset.id + '？')) return;
      try { await api('/sources/' + btn.dataset.id, { method: 'DELETE' }); toast('已删除'); render(); }
      catch (e) { toast(e.message, 'err'); }
    }));
  }

  function showFixpack(r) {
    const section = (id, title, text) => '<details style="margin-top:8px" open><summary><b>' + esc(title) + '</b> <button class="btn btn-sm" data-copy="' + id + '">复制</button></summary><pre id="' + id + '" style="white-space:pre-wrap;word-break:break-word;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;font-size:12px;max-height:280px;overflow:auto">' + esc(text) + '</pre></details>';
    const checklist = (r.checklist || []).map((x) => '<li>' + esc(x) + '</li>').join('');
    openModal(
      '<h3>官方页 GEO 修复包 · #' + esc(String(r.product_id)) + ' ' + esc(r.name || '') + '</h3>' +
      '<div class="muted small">' + esc(r.note || '') + ' · 已核验事实 ' + esc(String(r.facts_count || 0)) + ' 条 · 页面 URL：' + esc(r.url || '') + '</div>' +
      (r.placeholder_domain ? '<div class="art-warn" style="margin-top:6px">未找到官方链接，修复包里使用了占位域名 your-domain.example，请替换为官方域名/官方商品页 URL 后重新生成。</div>' : '') +
      section('fp-robots', 'robots.txt', r.robots_txt || '') +
      section('fp-llms', 'llms.txt', r.llms_txt || '') +
      section('fp-jsonld', 'JSON-LD（Product / FAQPage / Organization）', r.jsonld_text || '') +
      section('fp-page', '页面大纲 / 文案（人工确认后部署）', r.page_md || '') +
      '<details style="margin-top:8px"><summary><b>部署检查清单</b></summary><ul>' + checklist + '</ul></details>' +
      '<div class="modal-actions"><button class="btn btn-primary" id="fixpack-close">关闭</button></div>');
    const m = $('.modal'); if (m) m.classList.add('modal-wide');
    $('#fixpack-close').addEventListener('click', closeModal);
    $$('[data-copy]', $('#modal-root')).forEach((btn) => btn.addEventListener('click', async (ev) => {
      ev.preventDefault();
      const el = $('#' + btn.dataset.copy);
      const ok = el ? await copyText(el.textContent || '') : false;
      toast(ok ? '已复制' : '复制失败', ok ? 'ok' : 'err');
    }));
  }

  window.addEventListener('hashchange', render);
  window.addEventListener('DOMContentLoaded', render);
})();
