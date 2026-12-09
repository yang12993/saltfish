export interface AuthStatus {
  initialized: boolean;
  authenticated: boolean;
}

export interface MarketSummary {
  baseline_median?: number | null;
  diff_vs_median_pct?: number | null;
  position_label?: string;
  current?: { count?: number; min?: number; p25?: number; median?: number; max?: number };
  history?: { count?: number; min?: number; p25?: number; median?: number; max?: number };
}

export interface SellerSummary {
  head?: {
    display_name?: string;
    introduction?: string;
    item_count?: number;
    rate_count?: string;
    seller_credit?: string;
    buyer_credit?: string;
  };
  reputation?: {
    seller_positive_count?: string;
    seller_positive_rate?: string;
    buyer_positive_count?: string;
    buyer_positive_rate?: string;
    positive_rate?: number;
    total_ratings?: number;
    summary?: string;
  };
  stats?: {
    total_sampled: number;
    selling_count: number;
    sold_count: number;
    digital_selling_count: number;
    digital_sold_count: number;
    negative_rating_count: number;
  };
  items?: Array<{ item_id?: string; title?: string; price?: string; status?: string }>;
  ratings?: Array<{
    role_tag?: string;
    rate_text?: string;
    feedback?: string;
    gmt_create?: string;
    rater_nick?: string;
  }>;
}

export interface OcrSummary {
  enabled?: boolean;
  engine_available?: boolean;
  profile?: string;
  scanned_count?: number;
  matched_reports?: Array<{
    image_index: number;
    image_name: string;
    report_type: string;
    overall_verdict?: string;
    anomalies?: Array<{ part: string; detail: string; severity: 'hard' | 'soft' }>;
  }>;
  model?: string;
  capacity?: string;
  region?: string;
  lock_status?: string;
  battery_health_pct?: number | null;
  battery_replaced?: boolean;
  overall_verdict?: string;
  anomalies?: Array<{ part: string; detail: string; severity: 'hard' | 'soft' }>;
  hard_reject?: boolean;
  hard_reject_reasons?: string[];
  soft_warnings?: string[];
  provider?: string;
  preprocessed?: boolean;
}

export interface DealItem {
  item_id: string;
  task_id: string;
  title: string;
  price: number | null;
  price_raw: string;
  city: string;
  seller_id: string;
  seller_nick: string;
  seller_tags: string[];
  item_url: string;
  desktop_url: string;
  mobile_url: string;
  cover_url: string;
  image_urls: string[];
  total_image_count?: number;
  cached_image_count?: number;
  status: string;
  filter_reason: string;
  agent_reason: string;
  agent_score: number | null;
  inquiry_script: string;
  bargain_script: string;
  followup_status: string;
  user_note: string;
  first_seen_at: string;
  last_seen_at: string;
  notified_at: string;
  market_summary: MarketSummary;
  seller_summary: SellerSummary;
  ocr_summary?: OcrSummary;
  detail?: {
    desc?: string;
    publish_time?: string;
    want_count?: number;
    image_urls?: string[];
  };
  is_blacklisted?: boolean;
  blacklist_reason?: string;
}

export interface TaskMeta {
  id: string;
  name: string;
  keyword: string;
  enabled: boolean;
}

export interface DealsResponse {
  items: DealItem[];
  total: number;
  counts: Record<string, number>;
  tasks: TaskMeta[];
  followup_statuses: string[];
}

export interface WatchTaskConfig {
  id: string;
  name: string;
  enabled: boolean;
  keyword: string;
  min_price: number | null;
  max_price: number | null;
  personal_only: boolean;
  free_shipping: boolean;
  new_publish_option: string;
  region: string;
  decision_mode: 'ai' | 'keyword';
  keyword_rules: string[];
  account_strategy: string;
  account_state_file: string;
  must_include_any: string[];
  must_include_all: string[];
  exclude_words: string[];
  exclude_seller_tags: string[];
  cities: string[];
  max_pages: number | null;
  ocr_profile?: string;
  exclude_pickup_only?: boolean;
  ai_criteria: string;
}

export interface AccountInfo {
  name: string;
  cookie_count: number;
  has_login_cookies: boolean;
  updated_at: string;
  error: string;
}

export interface AccountsResponse {
  strategy: string;
  cooldown_sec: number;
  has_chrome_profile: boolean;
  accounts: AccountInfo[];
}

export interface BlacklistEntry {
  kind: 'seller' | 'item';
  value: string;
  reason: string;
  created_at: string;
}

export interface GuardState {
  task_id: string;
  consecutive_failures: number;
  last_reason: string;
  last_failure_at: string;
  paused_until: string;
  last_notified_date: string;
}

export interface LogEntry {
  seq: number;
  time: string;
  type: string;
  message: string;
  payload?: Record<string, unknown>;
}

export interface RunStatusResponse {
  running: boolean;
  action: string;
  current_task: string | null;
  started_at: string;
  finished_at: string;
  last_summary: Record<string, unknown> | null;
  last_error: string;
  logs: LogEntry[];
}

export interface RunHistoryRow {
  run_id: string;
  started_at: string;
  finished_at: string;
  status: string;
  summary: Record<string, unknown>;
}

export interface DecisionRecord {
  filename: string;
  is_pending: boolean;
  marks_count: number;
  blacklist_count: number;
  notifications_count: number;
  marks: Array<{ item_id: string; decision: string; reason: string; score?: number }>;
  blacklist: Array<{ kind: string; value: string; reason?: string }>;
  notifications: Array<{ item_id: string; title: string; score?: number; has_scripts?: boolean }>;
}

export interface SettingsPayload {
  accounts: { strategy: string; cooldown_sec: number };
  scraping: {
    max_pages_per_task: number;
    adaptive_extra_pages?: number;
    adaptive_page_new_ratio?: number;
    recheck_price_drops?: boolean;
    max_detail_per_task: number;
    high_value_burst_extra?: number;
    max_detail_requests_per_task?: number;
    max_images_per_item: number;
    delay_min_sec: number;
    delay_max_sec: number;
    sort_by: string;
    fetch_seller_profile: boolean;
    seller_profile_ttl_sec: number;
    price_history_days: number;
  };
  guard: { failure_threshold: number; pause_seconds: number };
  notification: {
    windows_toast: boolean;
    pcurl_to_mobile: boolean;
    no_proxy: boolean;
    wecom_scripts_mode: 'inline' | 'split' | 'log_only';
    verify_available_before_notify?: boolean;
    min_notify_score?: number;
    wecom_bound?: boolean;
    wecom_source?: string;
    wecom_masked_url?: string;
  };
  browser: {
    start_minimized: boolean;
    navigation_timeout_ms: number;
    no_proxy: boolean;
  };
  storage?: {
    candidate_retention_days: number;
    run_dirs?: number;
    file_count?: number;
    total_bytes?: number;
    total_mb?: number;
  };
  ocr?: {
    enabled: boolean;
    auto_filter_hard_defects: boolean;
    strict_camera_defect: boolean;
    max_images_to_scan: number;
    device?: 'auto' | 'gpu' | 'cpu';
    preprocess_images?: boolean;
    runtime?: {
      loaded: boolean;
      provider: string;
      is_gpu: boolean;
      available_providers: string[];
    };
  };
  maintenance?: {
    auto_prune_sold_on_scan: boolean;
    sold_check_interval_hours: number;
    sold_check_batch_size: number;
    cleanup_expired_images: boolean;
    last_sold_prune_at?: string;
  };
}

let onUnauthorizedHandler: (() => void) | null = null;
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorizedHandler = fn;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init: RequestInit = {}, skipAuthRedirect = false): Promise<T> {
  const res = await fetch(path, {
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(init.headers || {}),
    },
    ...init,
  });

  if (res.status === 401 && !skipAuthRedirect && onUnauthorizedHandler) {
    onUnauthorizedHandler();
  }

  let data: unknown = null;
  const text = await res.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (!res.ok) {
    const detail =
      data && typeof data === 'object' && 'detail' in data
        ? String((data as { detail: unknown }).detail)
        : `请求失败 (${res.status})`;
    throw new ApiError(res.status, detail);
  }
  return data as T;
}

export const api = {
  // Auth
  authStatus: () => request<AuthStatus>('/api/auth/status', {}, true),
  authSetup: (password: string) =>
    request<{ ok: boolean }>('/api/auth/setup', { method: 'POST', body: JSON.stringify({ password }) }, true),
  authLogin: (password: string) =>
    request<{ ok: boolean }>('/api/auth/login', { method: 'POST', body: JSON.stringify({ password }) }, true),
  authLogout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }, true),
  changePassword: (current_password: string, new_password: string) =>
    request<{ ok: boolean }>('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ current_password, new_password }),
    }),

  // Deals
  getDeals: (params: Record<string, string | number | undefined>) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== '') qs.set(k, String(v));
    }
    return request<DealsResponse>(`/api/deals?${qs.toString()}`);
  },
  getDeal: (itemId: string, taskId?: string) => {
    const qs = taskId ? `?task_id=${encodeURIComponent(taskId)}` : '';
    return request<DealItem>(`/api/deals/${encodeURIComponent(itemId)}${qs}`);
  },
  patchFollowup: (itemId: string, payload: { followup_status?: string; user_note?: string }, taskId?: string) => {
    const qs = taskId ? `?task_id=${encodeURIComponent(taskId)}` : '';
    return request<{ ok: boolean; followup_status: string; user_note: string }>(
      `/api/deals/${encodeURIComponent(itemId)}/followup${qs}`,
      { method: 'PATCH', body: JSON.stringify(payload) },
    );
  },
  blacklistDealSeller: (itemId: string, payload: { reason: string; dismiss_items: boolean }, taskId?: string) => {
    const qs = taskId ? `?task_id=${encodeURIComponent(taskId)}` : '';
    return request<{ ok: boolean; blacklisted_value: string; dismissed_count: number }>(
      `/api/deals/${encodeURIComponent(itemId)}/blacklist-seller${qs}`,
      { method: 'POST', body: JSON.stringify(payload) },
    );
  },
  markDeal: (itemId: string, payload: { decision: 'approved' | 'rejected'; reason: string; score?: number }) =>
    request<{ ok: boolean }>(`/api/deals/${encodeURIComponent(itemId)}/mark`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  checkDealAvailability: (itemId: string, taskId?: string) => {
    const qs = taskId ? `?task_id=${encodeURIComponent(taskId)}` : '';
    return request<{
      checked: boolean;
      available: boolean;
      item_status: number | null;
      item_status_str: string;
      reason: string;
      followup_status: string;
    }>(`/api/deals/${encodeURIComponent(itemId)}/check-availability${qs}`, { method: 'POST' });
  },
  syncDealImages: (itemId: string, taskId?: string) => {
    const qs = taskId ? `?task_id=${encodeURIComponent(taskId)}` : '';
    return request<{
      ok: boolean;
      image_urls: string[];
      cached_image_count: number;
      total_image_count: number;
    }>(`/api/deals/${encodeURIComponent(itemId)}/sync-images${qs}`, { method: 'POST' });
  },
  runDealOcr: (itemId: string, taskId?: string) => {
    const qs = taskId ? `?task_id=${encodeURIComponent(taskId)}` : '';
    return request<{ ok: boolean; ocr_summary: OcrSummary }>(
      `/api/deals/${encodeURIComponent(itemId)}/run-ocr${qs}`,
      { method: 'POST' },
    );
  },

  // Tasks
  getTasks: () => request<{ tasks: WatchTaskConfig[] }>('/api/tasks'),
  createTask: (task: WatchTaskConfig) =>
    request<{ ok: boolean; task: WatchTaskConfig }>('/api/tasks', { method: 'POST', body: JSON.stringify(task) }),
  updateTask: (taskId: string, task: WatchTaskConfig) =>
    request<{ ok: boolean; task: WatchTaskConfig }>(`/api/tasks/${encodeURIComponent(taskId)}`, {
      method: 'PUT',
      body: JSON.stringify(task),
    }),
  toggleTask: (taskId: string, enabled: boolean) =>
    request<{ ok: boolean; enabled: boolean }>(`/api/tasks/${encodeURIComponent(taskId)}/toggle`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled }),
    }),
  deleteTask: (taskId: string) =>
    request<{ ok: boolean }>(`/api/tasks/${encodeURIComponent(taskId)}`, { method: 'DELETE' }),

  // Accounts
  getAccounts: () => request<AccountsResponse>('/api/accounts'),
  importAccountJson: (name: string, raw_json: string) =>
    request<{ ok: boolean; name: string; cookie_count: number; has_login_cookies: boolean }>(
      '/api/accounts/import-json',
      { method: 'POST', body: JSON.stringify({ name, raw_json }) },
    ),
  importAccountHeader: (name: string, header: string) =>
    request<{ ok: boolean; name: string; cookie_count: number; has_login_cookies: boolean }>(
      '/api/accounts/import-header',
      { method: 'POST', body: JSON.stringify({ name, header }) },
    ),
  deleteAccount: (name: string) =>
    request<{ ok: boolean }>(`/api/accounts/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  checkLogin: () =>
    request<{ logged_in: boolean; gate: string; session_mode: string; account: string | null }>(
      '/api/accounts/check-login',
      { method: 'POST' },
    ),
  openLoginChrome: () =>
    request<{ ok: boolean; message: string }>('/api/accounts/open-login', { method: 'POST' }),

  // Risk
  getBlacklist: (kind?: string, q?: string) => {
    const qs = new URLSearchParams();
    if (kind) qs.set('kind', kind);
    if (q) qs.set('q', q);
    return request<{ items: BlacklistEntry[] }>(`/api/blacklist?${qs.toString()}`);
  },
  addBlacklist: (kind: 'seller' | 'item', value: string, reason: string) =>
    request<{ ok: boolean }>('/api/blacklist', {
      method: 'POST',
      body: JSON.stringify({ kind, value, reason }),
    }),
  deleteBlacklist: (kind: 'seller' | 'item', value: string) =>
    request<{ ok: boolean }>(
      `/api/blacklist?kind=${encodeURIComponent(kind)}&value=${encodeURIComponent(value)}`,
      { method: 'DELETE' },
    ),
  getGuard: () => request<{ states: GuardState[] }>('/api/guard'),
  resetGuard: (task_id?: string) =>
    request<{ ok: boolean; cleared: number }>('/api/guard/reset', {
      method: 'POST',
      body: JSON.stringify({ task_id: task_id || null }),
    }),

  // Runs
  getRunStatus: () => request<RunStatusResponse>('/api/runs/status'),
  triggerScan: (payload: { task_id?: string | null; guest?: boolean; dry_run?: boolean }) =>
    request<RunStatusResponse>('/api/runs/scan', { method: 'POST', body: JSON.stringify(payload) }),
  triggerPruneSold: (payload: { limit?: number | null; force?: boolean; dry_run?: boolean }) =>
    request<RunStatusResponse>('/api/runs/prune-sold', { method: 'POST', body: JSON.stringify(payload) }),
  getRunHistory: () => request<{ runs: RunHistoryRow[] }>('/api/runs/history'),
  getDecisions: () => request<{ decisions: DecisionRecord[] }>('/api/runs/decisions'),

  // Settings
  getSettings: () => request<SettingsPayload>('/api/settings'),
  updateSettings: (payload: Partial<SettingsPayload>) =>
    request<{ ok: boolean; settings: SettingsPayload }>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  bindWecom: (url: string, test = true) =>
    request<{ ok: boolean; masked_url: string; test_result?: { ok: boolean; error?: string } }>(
      '/api/settings/wecom/bind',
      { method: 'POST', body: JSON.stringify({ url, test }) },
    ),
  testWecom: () => request<{ ok: boolean; error?: string }>('/api/settings/wecom/test', { method: 'POST' }),
  unbindWecom: () => request<{ ok: boolean }>('/api/settings/wecom', { method: 'DELETE' }),
  cleanupCache: (days?: number, dry_run = false) =>
    request<{
      ok: boolean;
      result: {
        dry_run: boolean;
        retention_days: number;
        removed_dirs: number;
        removed_files: number;
        freed_mb: number;
        protected_dirs: number;
        before_mb: number;
        after_mb: number;
      };
      storage: NonNullable<SettingsPayload['storage']>;
    }>('/api/settings/cleanup-cache', {
      method: 'POST',
      body: JSON.stringify({ days: days ?? null, dry_run }),
    }),
};
