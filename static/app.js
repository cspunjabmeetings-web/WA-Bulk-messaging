/* WA Bulk Portal – front-end logic (Alpine.js) */
async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (res.status === 401) { location.href = '/login'; throw new Error('Not logged in'); }
  let data = null;
  try { data = await res.json(); } catch (_) { /* non-JSON */ }
  if (!res.ok) {
    let msg = data?.detail ?? `Request failed (${res.status})`;
    if (Array.isArray(msg)) msg = msg.map(e => e.msg).join('; ');
    throw new Error(msg);
  }
  return data;
}
const jsonOpts = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function portal() {
  return {
    tabs: [{ id: 'new', label: 'New campaign' }, { id: 'planner', label: 'Study Planner' }, { id: 'campaigns', label: 'Campaigns & reports' }, { id: 'blocklist', label: 'Blocklist' }, { id: 'settings', label: 'Settings' }],
    tab: 'new',
    toasts: [],
    settings: {}, sForm: {}, apiKeyInput: '',
    conn: { connected: false, loading: false },

    // new campaign
    drag: false, uploading: false, preview: null, phoneColumn: '',
    form: { name: '', message: '' }, imageFile: null, imageUrl: null,
    creating: false, testPhone: '', testing: false,

    // campaigns
    campaigns: [], current: null, recipients: { items: [], total: 0 },
    rFilter: '', rSearch: '', rPage: 1, poller: null,

    // blocklist
    reasonLabels: { stop: 'Replied STOP', abusive: 'Abusive / vulgar reply', not_interested: 'Not interested', other: 'Other' },
    blocked: { items: [], total: 0, all_total: 0 }, bSearch: '', bReason: '', bPage: 1,
    blockForm: { numbers: '', reason: 'stop', note: '' },
    blockDialog: { open: false, phone: '', reason: 'stop', note: '' },

    // study planner
    pView: 'list', plans: [], plan: null, pDefaults: { placeholders: {} },
    pUpload: null, pDateCol: '', pUploading: false, pCreating: false, pTesting: false, pTestPhone: '',
    pForm: {}, pRendered: {}, pPreviewKind: 'message', pRenderTimer: null, pPoller: null,
    pEdit: null, pDayFilter: '', pPlanFilter: '',
    planFilters: [{ id: '', label: 'Sab' }, { id: 'not_saved', label: '⚠️ Number save nahi kiya' }, { id: 'saved', label: '✅ Number saved' }],
    pToday: null, pJob: null, pJobHidden: false, pJobPoller: null,
    bulkLabels: { sent: '✅ Bhej diya', catchup: '✅ Maazrat + pichla aur aaj ka kaam', already: '☑️ Pehle mil chuka',
                  blocked: '⛔ Blocklist – nahi bheja', failed: '❌ Failed', nothing: '— Aaj koi kaam nahi',
                  not_ready: '— Aaj ka plan abhi nahi gaya' },
    dayStatusLabels: { pending: 'Pending', sent: 'Sent', failed: 'Failed', skipped: 'Skipped', missed: 'Missed' },
    previewKinds: [['message', '☀️ Subah'], ['reminder', '🌙 Raat'], ['catchup', '🙏 Maazrat']],
    dayFilters: [['', 'all'], ['upcoming', 'upcoming'], ['sent', 'sent'], ['problems', 'failed / missed'], ['skipped', 'skipped']],

    async init() {
      const h = location.hash.replace('#', '');
      if (this.tabs.some(t => t.id === h)) this.tab = h;
      window.addEventListener('hashchange', () => {
        const id = location.hash.replace('#', '');
        if (this.tabs.some(t => t.id === id) && id !== this.tab) this.go(id);
      });
      await this.loadSettings();
      this.checkConnection();
      this.loadCampaigns();
      this.loadBlocked();
      this.loadPlannerDefaults();
      if (this.tab === 'planner') this.loadPlans();
      setInterval(() => this.checkConnection(), 60000);
    },

    go(id) {
      this.tab = id; location.hash = id;
      if (id === 'campaigns') this.loadCampaigns();
      if (id === 'blocklist') this.loadBlocked();
      if (id === 'planner') { this.loadPlans(); if (this.plan) this.refreshPlan(); }
    },

    toast(msg, type = 'info') {
      const id = Date.now() + Math.random();
      this.toasts.push({ id, msg, type });
      setTimeout(() => this.toasts = this.toasts.filter(t => t.id !== id), type === 'error' ? 7000 : 3500);
    },

    // ---------------- settings / connection
    async loadSettings() {
      try {
        this.settings = await api('/api/settings');
        const { min_delay_sec, max_delay_sec, batch_size, batch_pause_sec, daily_limit, max_retries, planner_send_time, planner_reminder_time } = this.settings;
        this.sForm = { min_delay_sec, max_delay_sec, batch_size, batch_pause_sec, daily_limit, max_retries };
        this.plannerTimes = { planner_send_time, planner_reminder_time };
      } catch (e) { this.toast(e.message, 'error'); }
    },
    async saveSettings(values) {
      if (values.min_delay_sec > values.max_delay_sec) return this.toast('Min delay cannot be more than max delay', 'error');
      try {
        await api('/api/settings', jsonOpts('PUT', values));
        await this.loadSettings();
        this.toast('Settings saved');
        if ('api_key' in values) this.checkConnection(true);
      } catch (e) { this.toast(e.message, 'error'); }
    },
    async checkConnection(verbose = false) {
      this.conn.loading = true;
      try {
        this.conn = { ...(await api('/api/connection')), loading: false };
        if (verbose) this.toast(this.conn.connected ? 'WhatsApp session is connected ✅' : (this.conn.message || `Status: ${this.conn.status}`),
          this.conn.connected ? 'info' : 'error');
      } catch (e) { this.conn = { connected: false, loading: false, message: e.message }; }
    },

    // ---------------- contacts
    async pickContacts(file) {
      if (!file) return;
      this.uploading = true; this.preview = null;
      const fd = new FormData(); fd.append('file', file);
      try {
        this.preview = await api('/api/contacts/preview', { method: 'POST', body: fd });
        this.phoneColumn = this.preview.phone_column;
        if (!this.form.name) this.form.name = file.name.replace(/\.[^.]+$/, '') + ' – ' + new Date().toLocaleDateString();
      } catch (e) { this.toast(e.message, 'error'); }
      this.uploading = false;
    },
    async reparse() {
      const fd = new FormData(); fd.append('phone_column', this.phoneColumn);
      try {
        const filename = this.preview.filename;
        this.preview = { ...(await api(`/api/contacts/preview/${this.preview.upload_id}`, { method: 'POST', body: fd })), filename };
      } catch (e) { this.toast(e.message, 'error'); }
    },
    placeholderCols() {
      const cols = ['name'];
      (this.preview?.columns || []).forEach(c => { if (c !== this.phoneColumn && !cols.includes(c.toLowerCase())) cols.push(c); });
      return cols;
    },
    insertVar(col) {
      const el = this.$refs.msg, token = `{${col}}`;
      const s = el.selectionStart ?? this.form.message.length;
      this.form.message = this.form.message.slice(0, s) + token + this.form.message.slice(el.selectionEnd ?? s);
      this.$nextTick(() => { el.focus(); el.selectionStart = el.selectionEnd = s + token.length; });
    },

    // ---------------- image
    pickImage(file) {
      if (!file) return;
      if (!/^image\/(png|jpe?g)$/.test(file.type)) return this.toast('Only JPG or PNG images', 'error');
      if (file.size > 5 * 1024 * 1024) return this.toast('Image must be under 5 MB', 'error');
      this.clearImage();
      this.imageFile = file; this.imageUrl = URL.createObjectURL(file);
    },
    clearImage() { if (this.imageUrl) URL.revokeObjectURL(this.imageUrl); this.imageFile = null; this.imageUrl = null; },

    // ---------------- preview helpers
    firstVars() { return this.preview?.sample_valid?.[0]?.vars || { name: 'Ali' }; },
    renderPreview() {
      const vars = Object.fromEntries(Object.entries(this.firstVars()).map(([k, v]) => [k.toLowerCase(), v]));
      return this.form.message.replace(/\{\s*([^{}]+?)\s*\}/g, (m, k) => (k.toLowerCase() in vars ? vars[k.toLowerCase()] : m));
    },
    waFormat(text) {
      return escapeHtml(text)
        .replace(/\*([^*\n]+)\*/g, '<b>$1</b>').replace(/_([^_\n]+)_/g, '<i>$1</i>')
        .replace(/~([^~\n]+)~/g, '<s>$1</s>').replace(/```([^`]+)```/g, '<code>$1</code>');
    },
    estimate() {
      const n = this.preview?.valid_count || 0, s = this.settings;
      const avg = ((s.min_delay_sec || 8) + (s.max_delay_sec || 15)) / 2;
      const breaks = s.batch_size ? Math.floor(n / s.batch_size) * (s.batch_pause_sec || 0) : 0;
      const sec = n * avg + breaks;
      return sec < 3600 ? `${Math.ceil(sec / 60)} min` : `${(sec / 3600).toFixed(1)} hours`;
    },
    canSend() {
      return this.preview?.valid_count > 0 && this.form.name.trim() && (this.form.message.trim() || this.imageFile) && this.form.message.length <= 4096;
    },

    async sendTest() {
      this.testing = true;
      try {
        const r = await api('/api/test-message', jsonOpts('POST', { phone: this.testPhone, message: this.renderPreview() || 'Test message ✅' }));
        this.toast(`Test sent to ${r.phone} ✅`);
      } catch (e) { this.toast(e.message, 'error'); }
      this.testing = false;
    },

    async createCampaign() {
      if (!confirm(`Send this message to ${this.preview.valid_count} numbers?`)) return;
      this.creating = true;
      const fd = new FormData();
      fd.append('name', this.form.name.trim());
      fd.append('upload_id', this.preview.upload_id);
      fd.append('phone_column', this.phoneColumn);
      fd.append('filename', this.preview.filename || '');
      fd.append('message', this.form.message);
      fd.append('start_now', 'true');
      if (this.imageFile) fd.append('image', this.imageFile);
      try {
        const c = await api('/api/campaigns', { method: 'POST', body: fd });
        this.toast('Campaign started 🚀');
        this.preview = null; this.form = { name: '', message: '' }; this.clearImage();
        this.go('campaigns'); this.openCampaign(c.id);
      } catch (e) { this.toast(e.message, 'error'); this.loadCampaigns(); }
      this.creating = false;
    },

    // ---------------- campaigns
    async loadCampaigns() {
      try { this.campaigns = await api('/api/campaigns'); } catch (e) { this.toast(e.message, 'error'); }
    },
    async openCampaign(id) {
      this.rFilter = ''; this.rSearch = ''; this.rPage = 1;
      await this.refreshCurrent(id);
      this.loadRecipients();
      clearInterval(this.poller);
      this.poller = setInterval(() => {
        if (!this.current) return clearInterval(this.poller);
        if (this.current.status === 'running' || this.current.is_active) { this.refreshCurrent(this.current.id); this.loadRecipients(); }
      }, 3000);
    },
    closeCampaign() { clearInterval(this.poller); this.current = null; this.loadCampaigns(); },
    async refreshCurrent(id) {
      try { this.current = await api(`/api/campaigns/${id}`); } catch (e) { this.toast(e.message, 'error'); }
    },
    async loadRecipients() {
      if (!this.current) return;
      const p = new URLSearchParams({ page: this.rPage, page_size: 50 });
      if (this.rFilter) p.set('status', this.rFilter);
      if (this.rSearch) p.set('q', this.rSearch);
      try { this.recipients = await api(`/api/campaigns/${this.current.id}/recipients?${p}`); } catch (e) { this.toast(e.message, 'error'); }
    },
    async action(name) {
      try {
        const r = await api(`/api/campaigns/${this.current.id}/${name}`, { method: 'POST' });
        if (name === 'retry-failed') this.toast(`${r.requeued} numbers queued again – press Resume`);
        setTimeout(() => { this.refreshCurrent(this.current.id); this.loadRecipients(); }, 700);
      } catch (e) { this.toast(e.message, 'error'); }
    },
    async deleteCampaign() {
      try { await api(`/api/campaigns/${this.current.id}`, { method: 'DELETE' }); this.toast('Deleted'); this.closeCampaign(); }
      catch (e) { this.toast(e.message, 'error'); }
    },

    // ---------------- blocklist
    async loadBlocked() {
      const p = new URLSearchParams({ page: this.bPage, page_size: 50 });
      if (this.bSearch) p.set('q', this.bSearch);
      if (this.bReason) p.set('reason', this.bReason);
      try { this.blocked = await api(`/api/blocklist?${p}`); } catch (e) { this.toast(e.message, 'error'); }
    },
    blockResultToast(r) {
      let msg = `${r.added} added to blocklist`;
      if (r.already) msg += ` · ${r.already} were already there`;
      if (r.invalid_count) msg += ` · ${r.invalid_count} invalid`;
      this.toast(msg, r.added || r.already ? 'info' : 'error');
    },
    async addBlocked() {
      try {
        const r = await api('/api/blocklist', jsonOpts('POST', this.blockForm));
        this.blockResultToast(r);
        this.blockForm.numbers = ''; this.blockForm.note = '';
        this.loadBlocked();
      } catch (e) { this.toast(e.message, 'error'); }
    },
    async importBlocked(file) {
      if (!file) return;
      const fd = new FormData();
      fd.append('file', file); fd.append('reason', this.blockForm.reason); fd.append('note', this.blockForm.note);
      try { this.blockResultToast(await api('/api/blocklist/import', { method: 'POST', body: fd })); this.loadBlocked(); }
      catch (e) { this.toast(e.message, 'error'); }
    },
    async removeBlocked(id) {
      try { await api(`/api/blocklist/${id}`, { method: 'DELETE' }); this.toast('Removed from blocklist'); this.loadBlocked(); }
      catch (e) { this.toast(e.message, 'error'); }
    },
    openBlockDialog(phone) { this.blockDialog = { open: true, phone, reason: 'stop', note: '' }; },
    async quickBlock() {
      const d = this.blockDialog;
      try {
        this.blockResultToast(await api('/api/blocklist', jsonOpts('POST', { numbers: d.phone, reason: d.reason, note: d.note })));
        d.open = false;
        this.loadBlocked();
      } catch (e) { this.toast(e.message, 'error'); }
    },
    reasonClass(r) {
      return { stop: 'bg-amber-100 text-amber-800', abusive: 'bg-rose-100 text-rose-700',
               not_interested: 'bg-slate-100 text-slate-600', other: 'bg-slate-100 text-slate-600' }[r] || 'bg-slate-100';
    },

    // ---------------- study planner
    async loadPlannerDefaults() {
      try { this.pDefaults = await api('/api/planner/defaults'); } catch (e) { /* shown later if needed */ }
    },
    async loadPlans() {
      try { this.plans = await api('/api/planner/plans'); } catch (e) { this.toast(e.message, 'error'); }
      this.loadToday();
    },
    async loadToday() {
      try {
        this.pToday = await api('/api/planner/today');
        if (this.pToday.job) { this.pJob = this.pToday.job; if (this.pJob.running) this.pollJob(); }
      } catch (e) { this.toast(e.message, 'error'); }
    },
    pJobRunning() { return !!this.pJob?.running; },
    bulkEstimate(n) {
      const s = this.settings, avg = ((s.min_delay_sec || 8) + (s.max_delay_sec || 15)) / 2;
      const sec = Math.max(0, (n || 0) - 1) * avg + (n || 0) * 2;
      return sec < 90 ? `${Math.ceil(sec)} sec` : `${Math.ceil(sec / 60)} min`;
    },
    async sendAll(kind) {
      const n = kind === 'reminder' ? this.pToday.reminder_ready : this.pToday.morning_due;
      const what = kind === 'reminder' ? 'aaj raat ka reminder' : 'aaj ka study plan';
      if (!confirm(`${n} students ko ${what} abhi bhejein?\nAndazan waqt: ${this.bulkEstimate(n)}. Is dauran portal band na karein.`)) return;
      try {
        this.pJob = await api(`/api/planner/send-all?kind=${kind}`, { method: 'POST' });
        this.pJobHidden = false;
        this.pollJob();
      } catch (e) { this.toast(e.message, 'error'); }
    },
    pollJob() {
      clearInterval(this.pJobPoller);
      this.pJobPoller = setInterval(async () => {
        try { this.pJob = await api('/api/planner/send-all'); } catch (e) { return; }
        if (!this.pJob.running) {
          clearInterval(this.pJobPoller);
          this.toast(`Mukammal: ${this.pJob.sent} ko bhej diya` + (this.pJob.failed ? `, ${this.pJob.failed} failed` : ''),
                     this.pJob.failed || this.pJob.error ? 'error' : 'info');
          this.loadPlans();
          if (this.plan) this.refreshPlan();
        }
      }, 1500);
    },
    async stopAll() {
      try { this.pJob = await api('/api/planner/send-all/stop', { method: 'POST' }); this.toast('Rok raha hoon…'); }
      catch (e) { this.toast(e.message, 'error'); }
    },
    openNewPlan() {
      this.closePlan();
      this.pUpload = null; this.pDateCol = ''; this.pRendered = {}; this.pPreviewKind = 'message';
      this.pForm = {
        student_name: '', phone: '', number_saved: false,
        exam_date: localStorage.getItem('planner_last_exam_date') || '',
        send_time: this.settings.planner_send_time || '07:00', reminder_time: this.settings.planner_reminder_time || '21:00',
        message_template: this.pDefaults.message_template || '', reminder_template: this.pDefaults.reminder_template || '',
        catchup_template: this.pDefaults.catchup_template || '',
      };
      this.pView = 'new';
    },
    backToPlans() { this.closePlan(); this.pView = 'list'; this.loadPlans(); },
    async pickPlanSheet(file) {
      if (!file) return;
      this.pUploading = true; this.pUpload = null; this.pRendered = {};
      const fd = new FormData(); fd.append('file', file);
      try {
        this.pUpload = await api('/api/planner/preview', { method: 'POST', body: fd });
        this.pDateCol = this.pUpload.date_column;
        if (!this.pForm.student_name) this.pForm.student_name = file.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ');
        this.renderPlan(0);
      } catch (e) { this.toast(e.message, 'error'); }
      this.pUploading = false;
    },
    async reparsePlan() {
      const fd = new FormData(); fd.append('date_column', this.pDateCol);
      try {
        const filename = this.pUpload.filename;
        this.pUpload = { ...(await api(`/api/planner/preview/${this.pUpload.upload_id}`, { method: 'POST', body: fd })), filename };
        this.renderPlan(0);
      } catch (e) { this.toast(e.message, 'error'); }
    },
    // live preview of the 3 messages, rendered by the server exactly as they will be sent
    renderPlan(delay = 400) {
      clearTimeout(this.pRenderTimer);
      this.pRenderTimer = setTimeout(async () => {
        const f = this.pEdit || this.pForm;
        const body = { student_name: f.student_name, exam_date: f.exam_date || null, message_template: f.message_template,
                       reminder_template: f.reminder_template, catchup_template: f.catchup_template };
        if (this.pEdit) body.plan_id = this.plan.id;
        else if (this.pUpload) { body.upload_id = this.pUpload.upload_id; body.date_column = this.pDateCol; }
        else return;
        try { this.pRendered = await api('/api/planner/render', jsonOpts('POST', body)); } catch (e) { this.toast(e.message, 'error'); }
      }, delay);
    },
    insertPlanVar(ref, field, key) {
      const f = this.pEdit || this.pForm, el = document.getElementById(ref), token = `{${key}}`;
      const s = el?.selectionStart ?? f[field].length;
      f[field] = f[field].slice(0, s) + token + f[field].slice(el?.selectionEnd ?? s);
      this.$nextTick(() => { if (el) { el.focus(); el.selectionStart = el.selectionEnd = s + token.length; } });
      this.renderPlan();
    },
    resetTemplate(field) {
      (this.pEdit || this.pForm)[field] = this.pDefaults[field] || '';
      this.renderPlan(0);
    },
    planVarKeys(kind) {
      const keys = [...(this.pDefaults.placeholders?.[kind] || [])];
      if (kind !== 'catchup') (this.pEdit ? this.plan.task_columns : this.pUpload?.task_columns || []).forEach(c => { if (!keys.includes(c)) keys.push(c); });
      return keys;
    },
    tplFields(prefix) {
      return [{ f: 'message_template', k: 'message', ref: prefix + 'Msg', label: '☀️ Subah ka message' },
              { f: 'reminder_template', k: 'reminder', ref: prefix + 'Rem', label: '🌙 Raat ka reminder' },
              { f: 'catchup_template', k: 'catchup', ref: prefix + 'Cat', label: '🙏 Maazrat wala message (jab portal band raha ho)' }];
    },
    canCreatePlan() {
      const f = this.pForm;
      return this.pUpload && this.pUpload.upcoming_count > 0 && f.student_name.trim() && f.phone.trim() && f.send_time && f.reminder_time && f.reminder_time > f.send_time;
    },
    async saveDefaultTimes(f) {
      try {
        await api('/api/settings', jsonOpts('PUT', { planner_send_time: f.send_time, planner_reminder_time: f.reminder_time }));
        await this.loadSettings();
        this.toast(`Default time saved: subah ${f.send_time} · raat ${f.reminder_time}`);
      } catch (e) { this.toast(e.message, 'error'); }
    },
    async sendPlanTest() {
      const text = this.pRendered[this.pPreviewKind];
      if (!text) return this.toast('Pehle sheet upload karein', 'error');
      this.pTesting = true;
      try {
        const r = await api('/api/test-message', jsonOpts('POST', { phone: this.pTestPhone, message: text }));
        this.toast(`Test sent to ${r.phone} ✅`);
      } catch (e) { this.toast(e.message, 'error'); }
      this.pTesting = false;
    },
    async createPlan() {
      this.pCreating = true;
      try {
        const p = await api('/api/planner/plans', jsonOpts('POST', {
          ...this.pForm, exam_date: this.pForm.exam_date || null,
          upload_id: this.pUpload.upload_id, date_column: this.pDateCol, filename: this.pUpload.filename || '' }));
        if (this.pForm.exam_date) localStorage.setItem('planner_last_exam_date', this.pForm.exam_date);
        this.toast(`${p.student_name} ka study plan active ho gaya ✅`);
        this.pUpload = null;
        this.openPlan(p.id);
      } catch (e) { this.toast(e.message, 'error'); }
      this.pCreating = false;
    },
    async openPlan(id) {
      this.pEdit = null; this.pDayFilter = '';
      await this.refreshPlan(id);
      this.pView = 'detail';
      clearInterval(this.pPoller);
      this.pPoller = setInterval(() => { if (this.tab === 'planner' && this.plan && !this.pEdit) this.refreshPlan(); }, 20000);
    },
    closePlan() { clearInterval(this.pPoller); this.plan = null; this.pEdit = null; },
    async refreshPlan(id) {
      try { this.plan = await api(`/api/planner/plans/${id || this.plan.id}`); } catch (e) { this.toast(e.message, 'error'); }
    },
    async planAction(name) {
      try { this.plan = await api(`/api/planner/plans/${this.plan.id}/${name}`, { method: 'POST' });
            this.toast(name === 'pause' ? 'Plan pause ho gaya' : 'Plan dobara active ✅'); }
      catch (e) { this.toast(e.message, 'error'); }
    },
    async replacePlanSheet(file) {
      if (!file) return;
      if (!confirm('Aaj aur aage ki dates nayi sheet se badal di jayengi. Purani history rahegi. Continue?')) return;
      const fd = new FormData(); fd.append('file', file);
      try {
        const r = await api(`/api/planner/plans/${this.plan.id}/replace-sheet`, { method: 'POST', body: fd });
        this.plan = r.plan;
        this.toast(`Nayi sheet lag gayi: ${r.added} din add, ${r.removed} purane din hataye`);
      } catch (e) { this.toast(e.message, 'error'); }
    },
    async sendDay(d, kind) {
      const what = kind === 'reminder' ? 'raat ka reminder' : 'is din ka plan';
      if (!confirm(`${d.date_label} ka ${what} abhi ${this.plan.student_name} ko bhejein?`)) return;
      d._sending = true;
      try { await api(`/api/planner/days/${d.id}/send?kind=${kind}`, { method: 'POST' }); this.toast('Bhej diya ✅'); }
      catch (e) { this.toast(e.message, 'error'); }
      d._sending = false;
      this.refreshPlan();
    },
    async deletePlan() {
      if (!confirm(`${this.plan.student_name} ka study plan aur us ki report hamesha ke liye delete karein?`)) return;
      try { await api(`/api/planner/plans/${this.plan.id}`, { method: 'DELETE' }); this.toast('Deleted'); this.backToPlans(); }
      catch (e) { this.toast(e.message, 'error'); }
    },
    startEdit() {
      const p = this.plan;
      this.pEdit = { student_name: p.student_name, phone: p.raw_phone || p.phone, send_time: p.send_time, reminder_time: p.reminder_time,
                     exam_date: p.exam_date || '',
                     message_template: p.message_template, reminder_template: p.reminder_template, catchup_template: p.catchup_template };
      this.pPreviewKind = 'message';
      this.renderPlan(0);
    },
    async saveEdit() {
      if (this.pEdit.reminder_time <= this.pEdit.send_time) return this.toast('Reminder ka time subah ke time ke baad hona chahiye', 'error');
      try { this.plan = await api(`/api/planner/plans/${this.plan.id}`, jsonOpts('PUT', { ...this.pEdit, exam_date: this.pEdit.exam_date || null }));
            this.pEdit = null; this.toast('Plan update ho gaya ✅'); }
      catch (e) { this.toast(e.message, 'error'); }
    },
    // ✅ "number saved" tick (WhatsApp policy: only message students who saved our number)
    async toggleSaved(p) {
      const value = !p.number_saved;
      try {
        const r = await api(`/api/planner/plans/${p.id}/saved`, jsonOpts('POST', { number_saved: value }));
        p.number_saved = r.number_saved; p.number_saved_at = r.number_saved_at;
        if (this.plan && this.plan.id === p.id) Object.assign(this.plan, r);
        const row = this.plans.find(x => x.id === p.id); if (row && row !== p) Object.assign(row, r);
        this.toast(value ? `${p.student_name}: number saved ✅` : `${p.student_name}: number save nahi kiya`);
        this.loadToday();
      } catch (e) { this.toast(e.message, 'error'); }
    },
    filteredPlans() {
      const f = this.pPlanFilter;
      if (f === 'saved') return this.plans.filter(p => p.number_saved);
      if (f === 'not_saved') return this.plans.filter(p => !p.number_saved);
      return this.plans;
    },
    examLabel(e) {
      if (!e) return '';
      if (e.days_left > 1) return `⏳ Paper mein ${e.days_left} din baqi (kul ${e.total_days}) · ${e.date_label}`;
      if (e.days_left === 1) return `⏳ Kal se paper · ${e.date_label}`;
      if (e.days_left === 0) return `🎯 Aaj se paper · ${e.date_label}`;
      return `Exam guzar gaya (${e.date_label})`;
    },
    examPreview(iso) {
      if (!iso) return '';
      const today = new Date(); today.setHours(0, 0, 0, 0);
      const [y, m, d] = iso.split('-').map(Number);
      const left = Math.round((new Date(y, m - 1, d) - today) / 86400000);
      return left < 0 ? 'Ye date guzar chuki hai' : `Aaj se ${left} din baqi`;
    },
    filteredDays() {
      const days = this.plan?.days || [], f = this.pDayFilter;
      if (f === 'upcoming') return days.filter(d => !d.is_past);
      if (f === 'problems') return days.filter(d => ['failed', 'missed'].includes(d.status) || d.reminder_status === 'failed');
      return f ? days.filter(d => d.status === f) : days;
    },
    nextLabel(n) {
      if (!n) return '';
      if (this.settings.planner_auto_send === false) return 'Automatic band hai – 📤 button se bhejein';
      const what = { morning: 'subah ka plan', reminder: 'raat ka reminder', catchup: 'maazrat + pichla aur aaj ka kaam' }[n.kind];
      const when = n.due ? 'abhi (agle 1 minute mein)' : (n.today ? 'Aaj ' : n.tomorrow ? 'Kal ' : this.fmtDay(n.date) + ' ') + n.time;
      return `${when} · ${what}`;
    },
    fmtDay(iso) {
      if (!iso) return '';
      const [y, m, d] = iso.split('-');
      return `${d}-${m}-${y}`;
    },
    fmtTime(iso) {
      if (!iso) return '';
      return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z').toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
    },

    // ---------------- ui helpers
    statusClass(s) {
      return {
        running: 'bg-blue-100 text-blue-700', sending: 'bg-blue-100 text-blue-700', completed: 'bg-emerald-100 text-emerald-700',
        sent: 'bg-emerald-100 text-emerald-700', paused: 'bg-amber-100 text-amber-800', pending: 'bg-slate-100 text-slate-600',
        draft: 'bg-slate-100 text-slate-600', failed: 'bg-rose-100 text-rose-700', cancelled: 'bg-slate-200 text-slate-600',
        skipped: 'bg-slate-100 text-slate-500', active: 'bg-emerald-100 text-emerald-700', missed: 'bg-orange-100 text-orange-700',
      }[s] || 'bg-slate-100';
    },
    fmtDate(iso) {
      if (!iso) return '';
      const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z');
      return d.toLocaleString();
    },
  };
}
