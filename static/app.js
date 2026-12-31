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
    form: { name: '', message: '' }, imageFile: null, imageUrl: null, isVideo: false,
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
    // v1.4: daily note + message to students
    pNote: null, noteForm: { note: '', mode: 'today' }, noteSaving: false,
    bc: { saved: '', status: 'active', subject: '', q: '', selected: [], message: '', split: false, messageNotSaved: '',
          testPhone: '', testing: false, sending: false },
    bcPreview: { main: '', not_saved: '' }, bcRenderTimer: null, bcJob: null, bcJobPoller: null,
    bcLabels: { sent: '✅ Bhej diya', failed: '❌ Failed', blocked: '⛔ Blocklist – nahi bheja' },
    // v1.4: subject-wise bulk update
    su: { subjects: [], subject: '', selected: [], saved: '', mode: 'replace', find: '', replace: '', columns: [],
          matchCase: false, file: null, fileName: '', preview: null, loading: false, applying: false,
          notice: false, noticeMsg: '', history: [], result: null },
    suKindLabels: { change: '✏️ Badla', clear: '🗑 Khali (skip)', append: '➕ Jora', new: '🆕 Naya din' },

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

    // ---------------- image / video
    pickImage(file) {
      if (!file) return;
      const video = /\.(mp4|3gp)$/i.test(file.name);
      if (/\.mov$/i.test(file.name)) return this.toast('MOV video nahi chalti. Pehle MP4 mein convert karein.', 'error');
      if (!video && !/^image\/(png|jpe?g)$/.test(file.type)) return this.toast('Sirf JPG/PNG image ya MP4/3GP video', 'error');
      if (file.size > (video ? 50 : 5) * 1024 * 1024) return this.toast(video ? 'Video 50 MB se choti honi chahiye' : 'Image 5 MB se choti honi chahiye', 'error');
      this.clearImage();
      this.imageFile = file; this.isVideo = video; this.imageUrl = URL.createObjectURL(file);
    },
    clearImage() { if (this.imageUrl) URL.revokeObjectURL(this.imageUrl); this.imageFile = null; this.imageUrl = null; this.isVideo = false; },
    mediaSize() { return this.imageFile ? (this.imageFile.size / 1048576).toFixed(1) + ' MB' : ''; },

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
        let r;
        if (this.imageFile) {
          const fd = new FormData();
          fd.append('phone', this.testPhone); fd.append('message', this.renderPreview()); fd.append('image', this.imageFile);
          r = await api('/api/test-media', { method: 'POST', body: fd });
        } else {
          r = await api('/api/test-message', jsonOpts('POST', { phone: this.testPhone, message: this.renderPreview() || 'Test message ✅' }));
        }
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
      this.loadNote();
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
    async sendAll(kind, retry = false) {
      const n = retry ? this.pToday['retry_' + kind] : kind === 'reminder' ? this.pToday.reminder_ready : this.pToday.morning_due;
      const what = kind === 'reminder' ? 'aaj raat ka reminder' : 'aaj ka study plan';
      if (!confirm(`${n} ${retry ? 'failed ' : ''}students ko ${what} ${retry ? 'dobara' : 'abhi'} bhejein?\nAndazan waqt: ${this.bulkEstimate(n)}. Is dauran portal band na karein.`)) return;
      try {
        this.pJob = await api(`/api/planner/send-all?kind=${kind}&retry=${retry}`, { method: 'POST' });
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

    // ---------------- v1.4: daily "Important Note / Promotion"
    async loadNote() {
      try {
        const n = await api('/api/planner/note');
        const dirty = this.pNote && this.noteForm.note !== (this.pNote.active ? this.pNote.note : '');
        this.pNote = n;
        if (!dirty) this.noteForm = { note: n.active ? n.note : '', mode: n.mode || 'today' };
      } catch (e) { /* the card still works without it */ }
    },
    noteDirty() {
      if (!this.pNote) return false;
      const saved = this.pNote.active ? this.pNote.note : '';
      return this.noteForm.note.trim() !== saved.trim() || (this.noteForm.note.trim() && this.noteForm.mode !== this.pNote.mode);
    },
    async saveNote(clear = false) {
      if (clear && !confirm('Note hata dein? Aage ke messages mein nahi jayega.')) return;
      this.noteSaving = true;
      try {
        this.pNote = await api('/api/planner/note', jsonOpts('PUT', { note: clear ? '' : this.noteForm.note, mode: this.noteForm.mode }));
        this.noteForm = { note: this.pNote.active ? this.pNote.note : '', mode: this.pNote.mode };
        this.toast(this.pNote.active ? '📌 Note save ho gaya – aaj ke har subah wale message ke aakhir mein jayega' : 'Note hata diya');
      } catch (e) { this.toast(e.message, 'error'); }
      this.noteSaving = false;
    },

    // ---------------- v1.4: message to chosen students
    openBroadcast() {
      this.closePlan();
      this.pView = 'broadcast';
      this.bc.selected = [];
      this.bcPreview = { main: '', not_saved: '' };
      if (!this.plans.length) this.loadPlans();
      this.loadBroadcastStatus();
    },
    async loadBroadcastStatus() {
      try { const j = await api('/api/planner/broadcast'); if (j.total !== undefined) { this.bcJob = j; if (j.running) this.pollBroadcast(); } }
      catch (e) { /* ignore */ }
    },
    bcSubjects() {
      const seen = new Map();
      this.plans.forEach(p => (p.subjects || []).forEach(s => { const k = s.toLowerCase(); if (!seen.has(k)) seen.set(k, s); }));
      return [...seen.values()].sort((a, b) => a.localeCompare(b));
    },
    bcPlans() {
      const f = this.bc, q = f.q.trim().toLowerCase(), sub = f.subject.toLowerCase();
      return this.plans.filter(p =>
        (f.status === 'all' ? p.status !== 'completed' : p.status === f.status)
        && (f.saved === '' || (f.saved === 'saved') === !!p.number_saved)
        && (!sub || (p.subjects || []).some(s => s.toLowerCase() === sub))
        && (!q || p.student_name.toLowerCase().includes(q) || p.phone.includes(q.replace(/\D/g, '').replace(/^0+/, '') || '~')));
    },
    subjectsLabel(p) {
      const all = p.subjects || [], sub = this.bc.subject.toLowerCase();
      const first = all.filter(s => s.toLowerCase() === sub).concat(all.filter(s => s.toLowerCase() !== sub));
      return first.slice(0, 5).join(', ') + (all.length > 5 ? ` +${all.length - 5}` : '');
    },
    bcIsSel(id) { return this.bc.selected.includes(id); },
    bcToggle(id) {
      const i = this.bc.selected.indexOf(id);
      if (i >= 0) this.bc.selected.splice(i, 1); else this.bc.selected.push(id);
      this.bcRender();
    },
    bcAllVisibleSelected() { const v = this.bcPlans(); return v.length > 0 && v.every(p => this.bcIsSel(p.id)); },
    bcSelectVisible() {
      const v = this.bcPlans();
      if (this.bcAllVisibleSelected()) this.bc.selected = this.bc.selected.filter(id => !v.some(p => p.id === id));
      else v.forEach(p => { if (!this.bcIsSel(p.id)) this.bc.selected.push(p.id); });
      this.bcRender();
    },
    bcClear() { this.bc.selected = []; this.bcRender(); },
    bcChosen() { return this.plans.filter(p => this.bcIsSel(p.id)); },
    bcStats() {
      const chosen = this.bcChosen(), phones = new Set(), out = { total: chosen.length, unique: 0, saved: 0, not_saved: 0, blocked: 0 };
      chosen.forEach(p => {
        if (phones.has(p.phone)) return;
        phones.add(p.phone); out.unique++;
        out[p.number_saved ? 'saved' : 'not_saved']++;
        if (p.blocked) out.blocked++;
      });
      return out;
    },
    bcUsesSplit() { return this.bc.split && this.bc.messageNotSaved.trim().length > 0; },
    bcRender(delay = 350) {
      clearTimeout(this.bcRenderTimer);
      this.bcRenderTimer = setTimeout(async () => {
        const chosen = this.bcChosen();
        const first = this.bcUsesSplit() ? chosen.find(p => p.number_saved) : chosen[0];
        const firstNot = chosen.find(p => !p.number_saved);
        const one = async (plan, message) => message.trim()
          ? (await api('/api/planner/broadcast/render', jsonOpts('POST', { plan_id: plan?.id || null, message }))).text : '';
        try {
          this.bcPreview = {
            main: await one(first || (this.bcUsesSplit() ? null : firstNot), this.bc.message),
            not_saved: this.bcUsesSplit() ? await one(firstNot, this.bc.messageNotSaved) : '',
          };
        } catch (e) { this.toast(e.message, 'error'); }
      }, delay);
    },
    insertBcVar(ref, field, key) {
      const el = document.getElementById(ref), token = `{${key}}`;
      const s = el?.selectionStart ?? this.bc[field].length;
      this.bc[field] = this.bc[field].slice(0, s) + token + this.bc[field].slice(el?.selectionEnd ?? s);
      this.$nextTick(() => { if (el) { el.focus(); el.selectionStart = el.selectionEnd = s + token.length; } });
      this.bcRender(0);
    },
    bcCanSend() { return this.bc.selected.length > 0 && this.bc.message.trim() && !this.bcJob?.running && !this.pJobRunning(); },
    async bcTest(which = 'main') {
      const message = which === 'not_saved' ? this.bc.messageNotSaved : this.bc.message;
      if (!message.trim()) return this.toast('Pehle message likhein', 'error');
      const chosen = this.bcChosen();
      const sample = which === 'not_saved' ? chosen.find(p => !p.number_saved) : (this.bcUsesSplit() ? chosen.find(p => p.number_saved) : chosen[0]);
      this.bc.testing = true;
      try {
        const r = await api('/api/planner/broadcast/test', jsonOpts('POST', { phone: this.bc.testPhone, message, plan_id: sample?.id || null }));
        this.toast(`Test ${r.phone} par bhej diya ✅`);
      } catch (e) { this.toast(e.message, 'error'); }
      this.bc.testing = false;
    },
    async bcSend() {
      const st = this.bcStats();
      let msg = `${st.unique} students ko ye message abhi bhejein?`;
      if (this.bcUsesSplit()) msg += `\n✅ Saved: ${st.saved} (pehla message) · ⚠️ Not saved: ${st.not_saved} (doosra message)`;
      if (st.total > st.unique) msg += `\n${st.total - st.unique} plans ka number same hai – un ko ek hi message jayega.`;
      if (st.blocked) msg += `\n⛔ ${st.blocked} blocklist mein hain – un ko nahi jayega.`;
      msg += `\nAndazan waqt: ${this.bulkEstimate(st.unique - st.blocked)}. Is dauran portal band na karein.`;
      if (!confirm(msg)) return;
      this.bc.sending = true;
      try {
        this.bcJob = await api('/api/planner/broadcast', jsonOpts('POST', {
          plan_ids: this.bc.selected, message: this.bc.message,
          message_not_saved: this.bcUsesSplit() ? this.bc.messageNotSaved : null,
        }));
        this.pollBroadcast();
      } catch (e) { this.toast(e.message, 'error'); }
      this.bc.sending = false;
    },
    pollBroadcast() {
      clearInterval(this.bcJobPoller);
      this.bcJobPoller = setInterval(async () => {
        try { this.bcJob = await api('/api/planner/broadcast'); } catch (e) { return; }
        if (!this.bcJob.running) {
          clearInterval(this.bcJobPoller);
          this.toast(`Mukammal: ${this.bcJob.sent} ko bhej diya` + (this.bcJob.failed ? `, ${this.bcJob.failed} failed` : ''),
                     this.bcJob.failed || this.bcJob.error ? 'error' : 'info');
        }
      }, 1500);
    },
    async bcStop() {
      try { this.bcJob = await api('/api/planner/broadcast/stop', { method: 'POST' }); this.toast('Rok raha hoon…'); }
      catch (e) { this.toast(e.message, 'error'); }
    },

    // ---------------- v1.4: subject-wise bulk update
    async openSubjectUpdate() {
      this.closePlan();
      this.pView = 'subject';
      Object.assign(this.su, { subject: '', selected: [], preview: null, result: null, find: '', replace: '', file: null, fileName: '',
        noticeMsg: 'Assalam o Alaikum {name}! Aap ke {subject} study plan mein kuch tabdeeli ki gayi hai. Aane wale dinon ke messages naye plan ke mutabiq honge.' });
      if (!this.plans.length) this.loadPlans();
      await Promise.all([this.loadSubjects(), this.loadSuHistory()]);
    },
    async loadSubjects() {
      try { this.su.subjects = await api('/api/planner/subjects'); } catch (e) { this.toast(e.message, 'error'); }
    },
    async loadSuHistory() {
      try { this.su.history = await api('/api/planner/subject-update/history'); } catch (e) { /* ignore */ }
    },
    suEntry() { return this.su.subjects.find(s => s.key === this.su.subject) || null; },
    suPickSubject() { this.su.selected = []; this.suReset(); },
    suPlans() {
      const e = this.suEntry(); if (!e) return [];
      return e.plans.filter(p => this.su.saved === '' || (this.su.saved === 'saved') === p.number_saved);
    },
    suIsSel(id) { return this.su.selected.includes(id); },
    suToggle(id) { const i = this.su.selected.indexOf(id); if (i >= 0) this.su.selected.splice(i, 1); else this.su.selected.push(id); this.suReset(); },
    suAllSelected() { const v = this.suPlans(); return v.length > 0 && v.every(p => this.suIsSel(p.id)); },
    suSelectAll() {
      const v = this.suPlans();
      if (this.suAllSelected()) this.su.selected = this.su.selected.filter(id => !v.some(p => p.id === id));
      else v.forEach(p => { if (!this.suIsSel(p.id)) this.su.selected.push(p.id); });
      this.suReset();
    },
    suColumnChoices() {
      const skip = ['subject', 'subjects', 'mazmoon', 'course', 'course code', 'course_code'];
      const seen = new Map();
      this.plans.filter(p => this.su.selected.includes(p.id))
        .forEach(p => (p.task_columns || []).forEach(c => { const k = c.toLowerCase(); if (!skip.includes(k) && !seen.has(k)) seen.set(k, c); }));
      return [...seen.values()];
    },
    suToggleColumn(c) { const i = this.su.columns.indexOf(c); if (i >= 0) this.su.columns.splice(i, 1); else this.su.columns.push(c); this.suReset(); },
    suReset() { this.su.preview = null; this.su.result = null; },
    suPickFile(f) { if (!f) return; this.su.file = f; this.su.fileName = f.name; this.suReset(); },
    suCanPreview() {
      if (!this.su.subject || !this.su.selected.length || this.su.loading) return false;
      return this.su.mode === 'replace' ? this.su.find.trim().length > 0 : !!this.su.file;
    },
    async suPreview() {
      const fd = new FormData();
      fd.append('mode', this.su.mode); fd.append('subject', this.suEntry()?.subject || this.su.subject);
      fd.append('plan_ids', this.su.selected.join(','));
      if (this.su.mode === 'replace') {
        fd.append('find', this.su.find); fd.append('replace', this.su.replace);
        fd.append('columns', this.su.columns.join(',')); fd.append('match_case', this.su.matchCase ? 'true' : 'false');
      } else fd.append('file', this.su.file);
      this.su.loading = true; this.su.result = null;
      try { this.su.preview = await api('/api/planner/subject-update/preview', { method: 'POST', body: fd }); }
      catch (e) { this.toast(e.message, 'error'); }
      this.su.loading = false;
    },
    async suApply() {
      const t = this.su.preview.totals;
      let msg = `${t.plans_changed} students ke ${t.days_changed} din badlein?`;
      if (t.days_cleared) msg += `\n🗑 ${t.days_cleared} din khali ho kar skip honge.`;
      if (t.days_added) msg += `\n➕ ${t.days_added} din naye jure/bane.`;
      if (this.su.notice) msg += `\n✉️ Un students ko notice message bhi jayega.`;
      msg += '\nBaad mein "Wapas karein" (undo) se purana plan aa sakta hai.';
      if (!confirm(msg)) return;
      this.su.applying = true;
      try {
        this.su.result = await api('/api/planner/subject-update/apply', jsonOpts('POST', {
          preview_id: this.su.preview.preview_id, notice_message: this.su.notice ? this.su.noticeMsg : null }));
        this.su.preview = null;
        const r = this.su.result;
        this.toast(r.edit_id ? `✅ ${r.applied.length} students ke ${r.days} din update ho gaye` : 'Kuch update nahi hua', r.edit_id ? 'info' : 'error');
        if (r.notice && r.notice.total !== undefined) { this.bcJob = r.notice; this.pollBroadcast(); }
        else if (r.notice?.error) this.toast(r.notice.error, 'error');
        this.loadSubjects(); this.loadSuHistory(); this.loadPlans();
      } catch (e) { this.toast(e.message, 'error'); if (/purana/.test(e.message)) this.su.preview = null; }
      this.su.applying = false;
    },
    async suUndo(h) {
      if (!confirm(`"${h.subject}" ka ye update wapas karein?\nJo din is dauran bhej diye gaye wo waise hi rahenge.`)) return;
      try {
        const r = await api(`/api/planner/subject-update/${h.id}/undo`, { method: 'POST' });
        const u = r.undo_result;
        this.toast(`↩️ Wapas: ${u.restored + u.removed} din` + (u.not_restored.length ? `, ${u.not_restored.length} nahi ho sake` : ''),
                   u.not_restored.length ? 'error' : 'info');
        this.loadSuHistory(); this.loadSubjects(); this.loadPlans();
      } catch (e) { this.toast(e.message, 'error'); }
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
