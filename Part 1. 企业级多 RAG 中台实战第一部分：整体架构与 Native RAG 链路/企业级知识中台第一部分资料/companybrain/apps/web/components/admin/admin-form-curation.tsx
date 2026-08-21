"use client";

import { useEffect, useState } from "react";
import Link from "next/link";

import { AdminShell, AdminPageHead, PanelHead } from "./admin-pages";
import { ConfirmDialog } from "./admin-confirm-dialog";
import type { NaiveDocument, DocChunk, GbrainPageSource, KnowledgePageItem } from "../../lib/server/platform-store";

const KNOWLEDGE_SUBNAV = [
  { label: "资产总览", href: "/admin/knowledge-bases" },
  { label: "Gbrain 管理", href: "/admin/knowledge-bases/gbrain" },
  { label: "Naive RAG 管理", href: "/admin/knowledge-bases/naive" },
  { label: "GraphRAG 管理", href: "/admin/graph" }
];

async function api(path: string, init?: RequestInit) {
  const res = await fetch(`/api/platform/${path}`, { headers: { "content-type": "application/json" }, ...init });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.error || data?.message || `请求失败 ${res.status}`);
  return data;
}

function KnowledgeSubnav({ active }: { active: string }) {
  return (
    <nav className="curation-subnav" aria-label="知识库管理">
      {KNOWLEDGE_SUBNAV.map((item) => (
        <Link key={item.href} href={item.href} className={item.href === active ? "active" : ""}>{item.label}</Link>
      ))}
    </nav>
  );
}

// ========== 文档型:文档 → chunk 浏览 / 删除噪声 chunk ==========
export function AdminDocCurationWorkbench({ documents }: { documents: NaiveDocument[] }) {
  const [active, setActive] = useState(documents[0]?.documentId ?? "");
  const [pending, setPending] = useState<{ title: string; description: string; danger?: boolean; confirmText?: string; run: () => void } | null>(null);
  const [chunks, setChunks] = useState<DocChunk[]>([]);
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState("");

  const load = async (documentId: string, keep = false) => {
    if (!documentId) return;
    setLoading(true);
    if (!keep) setNotice("");
    try {
      const d = await api(`admin/doc-curation/chunks?documentId=${encodeURIComponent(documentId)}`);
      setChunks(d.chunks ?? []);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "加载失败");
      setChunks([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { if (active) void load(active); /* eslint-disable-next-line */ }, [active]);

  const remove = async (chunkId: string) => {
    setNotice("正在删除 chunk(真删 traditional_chunks)…");
    try {
      const r = await api("admin/doc-curation/chunk/delete", { method: "POST", body: JSON.stringify({ documentId: active, chunkId }) });
      setNotice(r.message || "已删除");
      await load(active, true);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "删除失败");
    }
  };

  return (
    <AdminShell active="/admin/knowledge-bases" title="Naive RAG 管理">
      <AdminPageHead eyebrow="文档型 · 可编辑管理" title="按文档查看切分 chunk,删除噪声片段" description="文档型知识按 chunk 切分后向量检索。这里能看到每个文档真实切出的 chunk,删除空白/页眉页脚/乱码等噪声 chunk——直接改写 traditional_chunks,检索即时生效。" />
      <KnowledgeSubnav active="/admin/knowledge-bases/naive" />
      {notice ? <p className="admin-console-notice" role="status">{notice}</p> : null}
      {documents.length === 0 ? (
        <section className="admin-panel"><p className="monitoring-empty">还没有真实入库的文档型资料。</p></section>
      ) : (
        <>
          <section className="admin-panel">
            <PanelHead eyebrow="选择文档" title="按文档查看 chunk" />
            <div className="curation-source-tabs">
              {documents.map((d) => (
                <button key={d.documentId} type="button" className={d.documentId === active ? "active" : ""} onClick={() => setActive(d.documentId)}>
                  {d.name}{d.scenarioName ? <small>{d.scenarioName}</small> : null}
                </button>
              ))}
            </div>
            <p className="curation-meta">共 <b>{chunks.length}</b> 个 chunk{loading ? " · 加载中…" : ""}</p>
          </section>
          <section className="admin-panel">
            <PanelHead eyebrow="chunk 列表" title="每个 chunk 的真实切分内容" />
            <div className="curation-chunk-list">
              {chunks.map((c) => (
                <article key={c.id}>
                  <header><b>#{c.chunkIndex}</b><span>{c.charCount} 字</span><button type="button" className="curation-danger" onClick={() => setPending({ title: "删除 chunk", description: `确认删除 #${c.chunkIndex} chunk？删除后不可恢复（直接改写 traditional_chunks）。`, danger: true, confirmText: "删除", run: () => remove(c.id) })}>删除</button></header>
                  <p>{c.text}</p>
                </article>
              ))}
              {!loading && chunks.length === 0 ? <p className="monitoring-empty">该文档暂无 chunk。</p> : null}
            </div>
          </section>
        </>
      )}
      <ConfirmDialog open={pending !== null} title={pending?.title ?? ""} description={pending?.description ?? ""} danger={pending?.danger} confirmText={pending?.confirmText} onConfirm={() => { const p = pending; setPending(null); if (p) p.run(); }} onCancel={() => setPending(null)} />
    </AdminShell>
  );
}

// ========== 知识页型:页面浏览 / 编辑标题正文(真改+重索引) ==========
export function AdminPageCurationWorkbench({ sources }: { sources: GbrainPageSource[] }) {
  const [active, setActive] = useState(sources[0]?.sourceId ?? "");
  const [pending, setPending] = useState<{ title: string; description: string; danger?: boolean; confirmText?: string; run: () => void } | null>(null);
  const [pages, setPages] = useState<KnowledgePageItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");

  const load = async (sourceId: string, keep = false) => {
    if (!sourceId) return;
    setLoading(true);
    if (!keep) setNotice("");
    try {
      const d = await api(`admin/page-curation/pages?sourceId=${encodeURIComponent(sourceId)}`);
      setPages(d.pages ?? []);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "加载失败");
      setPages([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { if (active) void load(active); /* eslint-disable-next-line */ }, [active]);

  const startEdit = (p: KnowledgePageItem) => { setEditing(p.slug); setTitle(p.title); setBody(p.body); };

  const save = async () => {
    if (!editing) return;
    setNotice("正在保存知识页(真改 + 重新索引)…");
    try {
      const r = await api("admin/page-curation/page/edit", { method: "POST", body: JSON.stringify({ sourceId: active, slug: editing, title, body }) });
      setNotice(r.message || "已保存");
      setEditing(null);
      await load(active, true);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "保存失败");
    }
  };

  return (
    <AdminShell active="/admin/knowledge-bases" title="Gbrain 管理">
      <AdminPageHead eyebrow="知识页型 · 可编辑管理" title="编辑结构化知识页的标题与正文" description="知识页型是人工/编译生成的结构化页面。这里可以直接修订页面标题与 Markdown 正文,保存后真实写回并重新切分索引——比删 chunk 更适合纠正事实、补充内容。" />
      <KnowledgeSubnav active="/admin/knowledge-bases/gbrain" />
      {notice ? <p className="admin-console-notice" role="status">{notice}</p> : null}
      {sources.length === 0 ? (
        <section className="admin-panel"><p className="monitoring-empty">还没有真实入库的知识页型资料。</p></section>
      ) : (
        <>
          <section className="admin-panel">
            <PanelHead eyebrow="选择知识库" title="按知识库查看页面" />
            <div className="curation-source-tabs">
              {sources.map((s) => (
                <button key={s.sourceId} type="button" className={s.sourceId === active ? "active" : ""} onClick={() => setActive(s.sourceId)}>
                  {s.name}{s.scenarioName ? <small>{s.scenarioName}</small> : null}
                </button>
              ))}
            </div>
            <p className="curation-meta">共 <b>{pages.length}</b> 个知识页{loading ? " · 加载中…" : ""}</p>
          </section>
          <section className="admin-panel">
            <PanelHead eyebrow="知识页" title="页面标题与正文(可编辑)" />
            <div className="curation-page-list">
              {pages.map((p) => (
                <article key={p.slug}>
                  {editing === p.slug ? (
                    <div className="curation-edit-form">
                      <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="标题" />
                      <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={10} placeholder="Markdown 正文" />
                      <div className="curation-edit-actions">
                        <button type="button" className="curation-primary" onClick={() => setPending({ title: "确认覆盖知识页", description: "保存将覆盖该知识页正文并重新索引，确认覆盖？", confirmText: "保存", run: save })}>保存并重索引</button>
                        <button type="button" onClick={() => setEditing(null)}>取消</button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <header><b>{p.title}</b><span>{p.slug}</span><button type="button" onClick={() => startEdit(p)}>编辑</button></header>
                      <pre>{p.body.slice(0, 600)}{p.body.length > 600 ? "…" : ""}</pre>
                    </>
                  )}
                </article>
              ))}
              {!loading && pages.length === 0 ? <p className="monitoring-empty">该知识库暂无页面。</p> : null}
            </div>
          </section>
        </>
      )}
      <ConfirmDialog open={pending !== null} title={pending?.title ?? ""} description={pending?.description ?? ""} danger={pending?.danger} confirmText={pending?.confirmText} onConfirm={() => { const p = pending; setPending(null); if (p) p.run(); }} onCancel={() => setPending(null)} />
    </AdminShell>
  );
}
