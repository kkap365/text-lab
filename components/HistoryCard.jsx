"use client";

// 历史记录卡片。展示当前用户自己的分析记录，支持翻页和删除。
//
// 注意两点：
// 1. 必须带 token —— 后端的 /api/history 按 user_id 过滤，不带 token 会 401。
// 2. 删除用的是 /api/history/{id}，后端会校验这条记录是不是当前用户的：
//    不存在返回 404、不属于自己返回 403。
import { useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE_URL;
const PAGE_SIZE = 5;

export default function HistoryCard({ token }) {
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    if (!token) {
      setData(null);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const res = await fetch(
        `${API}/api/history?page=${page}&size=${PAGE_SIZE}`,
        { headers: { Authorization: `Bearer ${token}` } },
      );
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `加载失败：${res.status}`);
      }
      setData(await res.json());
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [token, page]);

  useEffect(() => {
    load();
  }, [load]);

  async function handleDelete(id) {
    setError("");
    try {
      const res = await fetch(`${API}/api/history/${id}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `删除失败：${res.status}`);
      }
      // 删完重新拉当前页；如果这页空了且不是第一页，退回上一页
      if (data && data.records.length === 1 && page > 1) {
        setPage(page - 1);
      } else {
        load();
      }
    } catch (e) {
      setError(e.message);
    }
  }

  const records = data?.records ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <article className="panel panel-full lab-panel card">
      <div className="panel-heading">
        <p className="section-kicker">历史记录</p>
        <h3>我的分析记录</h3>
      </div>

      {!token && <p className="lab-count">登录后才能看到自己的记录。</p>}

      {token && loading && <p className="lab-count">加载中…</p>}

      {token && !loading && records.length === 0 && (
        <p className="lab-count">还没有记录，先去分析一段文本吧。</p>
      )}

      {error && <p className="lab-error">{error}</p>}

      {token && records.length > 0 && (
        <>
          <ul className="history-list">
            {records.map((item) => (
              <li key={item.id} className="history-item">
                <div className="history-text">
                  <p>{item.text}</p>
                  <p className="history-pinyin">{item.pinyin}</p>
                </div>
                <div className="history-meta">
                  <span className="history-label">{item.label}</span>
                  <span className="history-score">{item.score}</span>
                  <button
                    type="button"
                    className="history-delete"
                    onClick={() => handleDelete(item.id)}
                  >
                    删除
                  </button>
                </div>
              </li>
            ))}
          </ul>

          <div className="history-pager">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage(page - 1)}
            >
              上一页
            </button>
            <span>
              {page} / {totalPages}（共 {total} 条）
            </span>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage(page + 1)}
            >
              下一页
            </button>
          </div>
        </>
      )}
    </article>
  );
}
