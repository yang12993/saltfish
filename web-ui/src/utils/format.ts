export const FOLLOWUP_LABELS: Record<string, string> = {
  to_contact: '待联系',
  chatted: '已私聊',
  bargaining: '砍价中',
  bought: '已拍下',
  expired: '已失效',
  dismissed: '不合适',
};

export const FOLLOWUP_BADGE_CLASSES: Record<string, string> = {
  to_contact: 'bg-amber-50 text-amber-800 border-amber-200',
  chatted: 'bg-sky-50 text-sky-800 border-sky-200',
  bargaining: 'bg-violet-50 text-violet-800 border-violet-200',
  bought: 'bg-emerald-50 text-emerald-800 border-emerald-200',
  expired: 'bg-stone-100 text-stone-500 border-stone-200',
  dismissed: 'bg-rose-50 text-rose-700 border-rose-200',
};

export function formatRelativeTime(iso: string): string {
  if (!iso) return '-';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const diffSec = Math.floor((Date.now() - date.getTime()) / 1000);
  if (diffSec < 60) return '刚刚';
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`;
  if (diffSec < 86400 * 7) return `${Math.floor(diffSec / 86400)} 天前`;
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

export function formatPrice(price: number | null, fallback = ''): string {
  if (price === null || price === undefined || Number.isNaN(price)) return fallback || '-';
  return Number.isInteger(price) ? `¥${price}` : `¥${price.toFixed(2)}`;
}
