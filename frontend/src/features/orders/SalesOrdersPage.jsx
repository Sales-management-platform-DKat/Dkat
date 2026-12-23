import React, { useEffect, useState } from 'react';
import { errorMessage, useLanguage } from '../../i18n/index.js';
import { confirmAction } from '../../components/overlay/index.js';
import { cancelSalesOrder, confirmSalesOrderPayment, getSalesOrder, listSalesOrders, refundSalesOrder } from './api.js';

const stateText = { PENDING: 'Chờ thanh toán', PAID: 'Đã thanh toán', CANCELLED: 'Đã hủy', REFUNDED: 'Đã hoàn tiền' };
export default function SalesOrdersPage({ branchId, canRefund = false }) {
  const { t, formatCurrency, formatDateTime } = useLanguage();
  const [orders, setOrders] = useState([]);
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('');
  const [sort, setSort] = useState('-createdAt');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      setSearch(query.trim());
      setPage(1);
    }, 250);
    return () => clearTimeout(timer);
  }, [query]);

  async function reload(term = search) {
    setLoading(true);
    setError('');
    try {
      setOrders(await listSalesOrders({ branchId, keyword: term, status: status || undefined, sort, page, size: pageSize }));
    } catch (e) {
      setOrders([]);
      setError(errorMessage(e, 'Không tải được đơn bán.'));
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => { reload(); }, [branchId, search, status, sort, page, pageSize]);

  function toggleColumnSort(field, defaultDesc = false) {
    setPage(1);
    setSort((current) => {
      if (defaultDesc) return current === `-${field}` ? field : `-${field}`;
      return current === field ? `-${field}` : field;
    });
  }

  function sortIndicator(field) {
    if (sort === field) return ' ↑';
    if (sort === `-${field}`) return ' ↓';
    return ' ↕';
  }

  function resetFilters() {
    setQuery('');
    setSearch('');
    setStatus('');
    setSort('-createdAt');
    setPage(1);
  }

  const hasActiveFilters = Boolean(query.trim() || status || sort !== '-createdAt');
  const hasNextPage = orders.length === pageSize;

  async function open(order) { setError(''); try { setSelected(await getSalesOrder(order.salesOrderId)); } catch (e) { setError(errorMessage(e, 'Không tải được chi tiết đơn.')); } }
  async function act(action) {
    if (!selected) return; let reason = '';
    if (action === 'cancel' || action === 'refund') {
      const answer = await confirmAction({
        tone: 'danger', requireReason: true,
        title: { key: action === 'refund' ? 'order.refund.title' : 'order.cancel.title', values: { code: selected.orderCode } },
        description: action === 'refund' ? 'order.refund.description' : 'order.cancel.description',
        confirmLabel: action === 'refund' ? 'Hoàn tiền' : 'Hủy đơn', cancelLabel: 'Quay lại',
        reasonLabel: action === 'refund' ? 'Nhập lý do hoàn tiền' : 'Nhập lý do hủy',
      });
      if (!answer) return;
      reason = answer.reason;
    }
    setBusy(true); setError('');
    try {
      let result;
      if (action === 'pay') result = await confirmSalesOrderPayment(selected.salesOrderId, { paymentMethod: 'CASH', amount: Number(selected.totalAmount) });
      if (action === 'cancel') result = await cancelSalesOrder(selected.salesOrderId, reason.trim());
      if (action === 'refund') result = await refundSalesOrder(selected.salesOrderId, reason.trim());
      setSelected(result); await reload();
    } catch (e) { setError(errorMessage(e, 'Không cập nhật được đơn bán.')); } finally { setBusy(false); }
  }
  return <>
    <div className="toolbar product-toolbar">
      <div className="product-search-box">
        <input aria-label={t('Tìm đơn bán')} placeholder={t('Tìm mã đơn, khách hàng, SĐT hoặc sản phẩm')} value={query} onChange={e => setQuery(e.target.value)} />
        {query && <button type="button" className="product-search-clear" aria-label={t('Xóa tìm kiếm')} onClick={() => setQuery('')}>×</button>}
      </div>
      <select aria-label={t('Trạng thái')} value={status} onChange={e => { setStatus(e.target.value); setPage(1); }}>
        <option value="">{t('Mọi trạng thái')}</option>
        <option value="PENDING">{t(stateText.PENDING)}</option>
        <option value="PAID">{t(stateText.PAID)}</option>
        <option value="CANCELLED">{t(stateText.CANCELLED)}</option>
      </select>
      <select aria-label={t('Sắp xếp')} value={sort} onChange={e => { setSort(e.target.value); setPage(1); }}>
        <option value="-createdAt">{t('Mới nhất')}</option>
        <option value="createdAt">{t('Cũ nhất')}</option>
        <option value="-totalAmount">{t('Tổng tiền giảm dần')}</option>
        <option value="totalAmount">{t('Tổng tiền tăng dần')}</option>
        <option value="orderCode">{t('Mã đơn A → Z')}</option>
        <option value="-orderCode">{t('Mã đơn Z → A')}</option>
      </select>
      {hasActiveFilters && <button type="button" className="btn outline" onClick={resetFilters}>{t('Xóa bộ lọc')}</button>}
      <span className="muted small">{orders.length} {t('đơn bán')}</span>
    </div>
    {error && <div className="notice error-state" role="alert">{t(error)}</div>}
    <section className="panel">{loading ? <p role="status" className="muted">{t('Đang tải đơn bán…')}</p> : !orders.length ? <div className="empty"><h3>{t('Chưa có đơn bán')}</h3><p>{query || status ? t('Thử từ khóa hoặc bộ lọc khác.') : t('Các đơn được tạo từ quầy bán hàng sẽ hiển thị tại đây.')}</p></div> : <>
      <div className="table-wrap"><table><thead><tr>
        <th><button type="button" className="sort-th-btn" onClick={() => toggleColumnSort('orderCode')}>{t('Mã đơn')}<span aria-hidden="true">{sortIndicator('orderCode')}</span></button></th>
        <th>{t('Chi nhánh')}</th>
        <th>{t('Khách hàng')}</th>
        <th><button type="button" className="sort-th-btn" onClick={() => toggleColumnSort('createdAt', true)}>{t('Ngày tạo')}<span aria-hidden="true">{sortIndicator('createdAt')}</span></button></th>
        <th><button type="button" className="sort-th-btn" onClick={() => toggleColumnSort('totalAmount', true)}>{t('Tổng tiền')}<span aria-hidden="true">{sortIndicator('totalAmount')}</span></button></th>
        <th><button type="button" className="sort-th-btn" onClick={() => toggleColumnSort('status')}>{t('Trạng thái')}<span aria-hidden="true">{sortIndicator('status')}</span></button></th>
        <th />
      </tr></thead><tbody>{orders.map(o => <tr key={o.salesOrderId}><td><strong>{o.orderCode}</strong></td><td>{o.branchName}</td><td>{o.customerName || t('Khách vãng lai')}</td><td>{o.createdAt ? formatDateTime(new Date(o.createdAt)) : '—'}</td><td>{formatCurrency(Number(o.totalAmount))}</td><td>{t(stateText[o.status] || o.status)}</td><td><button className="link" onClick={() => open(o)}>{t('Chi tiết')}</button></td></tr>)}</tbody></table></div>
      <div className="product-pagination">
        <div className="actions">
          <select aria-label={t('Số dòng mỗi trang')} value={pageSize} onChange={e => { setPageSize(Number(e.target.value)); setPage(1); }}>
            {[25, 50, 100].map(size => <option key={size} value={size}>{size} / {t('Trang')}</option>)}
          </select>
          <span className="muted small">{t('Trang')} {page}</span>
        </div>
        <div className="actions">
          <button type="button" className="btn outline" disabled={page <= 1 || loading} onClick={() => setPage(p => Math.max(1, p - 1))}>{t('Trang trước')}</button>
          <button type="button" className="btn outline" disabled={!hasNextPage || loading} onClick={() => setPage(p => p + 1)}>{t('Trang sau')}</button>
        </div>
      </div>
    </>}</section>
    {selected && <div className="overlay" role="presentation" onMouseDown={e => e.target === e.currentTarget && setSelected(null)}><section className="dialog" role="dialog" aria-modal="true" aria-labelledby="sales-detail-title"><div className="section-title"><div><h2 id="sales-detail-title">{selected.orderCode}</h2><p className="muted">{selected.branchName} · {t(stateText[selected.status] || selected.status)}</p></div><button className="link" onClick={() => setSelected(null)} aria-label={t('Đóng')}>×</button></div><div className="table-wrap"><table><thead><tr><th>{t('Sản phẩm')}</th><th>SKU</th><th>{t('Số lượng')}</th><th>{t('Thành tiền')}</th></tr></thead><tbody>{(selected.items || []).map(line => <tr key={line.variantId}><td>{line.productName}</td><td>{line.sku}</td><td>{line.quantity}</td><td>{formatCurrency(Number(line.lineTotal))}</td></tr>)}</tbody></table></div><p>{t('Tạm tính')}: {formatCurrency(Number(selected.subtotal))} · {t('Chiết khấu')}: {formatCurrency(Number(selected.discountAmount))}</p><p><strong>{t('Tổng tiền')}: {formatCurrency(Number(selected.totalAmount))}</strong></p>{selected.payments?.map(p => <p key={p.paymentId}>{t('Thanh toán')}: {t(p.paymentMethod)} · {t(p.status)} · {formatCurrency(Number(p.amount))}</p>)}<div className="actions wrap">{selected.status === 'PENDING' && <><button className="btn primary" disabled={busy} onClick={() => act('pay')}>{t('Xác nhận đã nhận tiền mặt')}</button><button className="btn outline" disabled={busy} onClick={() => act('cancel')}>{t('Hủy đơn')}</button></>}{selected.status === 'PAID' && canRefund && <button className="btn outline" disabled={busy} onClick={() => act('refund')}>{t('Hoàn tiền')}</button>}</div></section></div>}
  </>;
}
