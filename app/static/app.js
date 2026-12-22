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
  const JOB_TYPE_LABEL = { question_mining: '问题挖掘', url: '商品链接', text: '文本', pdf: 'PDF', excel: 'Excel/CSV', image: '图片' };
  const QQ_FILTER = { intent: '', keyOnly: false };
  const UNIT_HINT = { price: '元' };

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
    $$('.nav-item').forEach((a) =>
      a.classList.toggle('active', a.dataset.nav === (ctx.name === 'product' ? 'products' : ctx.name)));
    try {
      if (ctx.name === 'product') await viewProduct(ctx.id);
      else if (ctx.name === 'jobs') await viewJobs();
      else if (ctx.name === 'questions') await viewQuestions();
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
    return '<tr data-pid="' + prm.id + '">' +
      '<td class="p-key">' + esc(prm.key) + '</td>' +
      '<td class="p-val">' + esc(prm.value) + (prm.unit ? ' <span class="unit">' + esc(prm.unit) + '</span>' : '') + '</td>' +
      '<td class="p-src">' + (prm.source ? esc(prm.source) : '<span class="muted">—</span>') +
        (prm.source_url ? '<div><a class="small" href="' + esc(prm.source_url) + '" target="_blank" rel="noopener">来源链接</a></div>' : '') + '</td>' +
      '<td class="p-cond">' + (prm.test_conditions ? esc(prm.test_conditions) : '<span class="muted">未标注</span>') + '</td>' +
      '<td><input type="checkbox" class="chk-verify" ' + (prm.verified ? 'checked' : '') + ' title="人工核对确认"></td>' +
      '<td class="p-actions"><button class="btn btn-sm btn-edit">编辑</button> <button class="btn btn-sm btn-del">删除</button></td>' +
    '</tr>';
  }

  function editRowHtml(prm) {
    return '<td><input class="e-key" value="' + esc(prm.key) + '"></td>' +
      '<td><div class="e-row"><input class="e-val" value="' + esc(prm.value) + '"><input class="e-unit" value="' + esc(prm.unit) + '" placeholder="单位"></div></td>' +
      '<td><input class="e-src" value="' + esc(prm.source) + '"></td>' +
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
    const filtered = all.filter((q) =>
      (!QQ_FILTER.intent || q.intent === QQ_FILTER.intent) && (!QQ_FILTER.keyOnly || q.is_key));
    const keyList = filtered.filter((q) => q.is_key);
    const otherList = filtered.filter((q) => !q.is_key);
    const covered = intents.filter((i) => counts[i]).length;
    const prods = new Set(all.map((q) => q.product_id)).size;

    const row = (q) =>
      '<div class="q-item' + (q.is_key ? ' is-key' : '') + '">' +
        '<a class="small qrow-prod" href="#/products/' + q.product_id + '" title="' + esc(q.product_name || '') + '">' + esc(q.product_name || ('#' + q.product_id)) + '</a>' +
        '<span class="q-intent">' + esc(q.intent) + '</span>' +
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
        '<div class="stat"><div class="stat-num">' + prods + '</div><div class="stat-label">涉及商品</div></div>' +
      '</section>' +
      '<section class="card">' +
        '<div class="q-filters">' +
          '<select id="qq-intent"><option value="">全部意图（' + all.length + '）</option>' +
            intents.map((i) => '<option value="' + esc(i) + '"' + (QQ_FILTER.intent === i ? ' selected' : '') + '>' + esc(i) + '（' + (counts[i] || 0) + '）</option>').join('') +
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
    $('#qq-keyonly').addEventListener('change', (e) => { QQ_FILTER.keyOnly = e.target.checked; render(); });
  }

  window.addEventListener('hashchange', render);
  window.addEventListener('DOMContentLoaded', render);
})();
