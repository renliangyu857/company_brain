"use client";

import { useEffect, useState } from "react";

import { AdminShell, AdminPageHead, PanelHead } from "./admin-pages";
import { ConfirmDialog } from "./admin-confirm-dialog";
import type { GraphCurationSource, GraphCurationDetail } from "../../lib/server/platform-store";

async function api(path: string, init?: RequestInit) {
  const res = await fetch(`/api/platform/${path}`, { headers: { "content-type": "application/json" }, ...init });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.error || data?.message || `请求失败 ${res.status}`);
  return data;
}

export function AdminGraphCurationWorkbench({ sources }: { sources: GraphCurationSource[] }) {
  const [activeSource, setActiveSource] = useState<string>(sources[0]?.sourceId ?? "");
  const [detail, setDetail] = useState<GraphCurationDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [pending, setPending] = useState<{ title: string; description: string; danger?: boolean; confirmText?: string; run: () => void } | null>(null);
  const [mergeTarget, setMergeTarget] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editType, setEditType] = useState("");
  const [editDesc, setEditDesc] = useState("");

  const loadDetail = async (sourceId: string, keepNotice = false) => {
    if (!sourceId) return;
    setLoading(true);
    if (!keepNotice) setNotice("");
    try {
      const d = await api(`admin/graph-curation/detail?sourceId=${encodeURIComponent(sourceId)}`);
      setDetail(d);
      setSelected([]);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "加载失败");
      setDetail(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (activeSource) void loadDetail(activeSource);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSource]);

  const toggleSelect = (name: string) =>
    setSelected((prev) => (prev.includes(name) ? prev.filter((n) => n !== name) : [...prev, name]));

  const doMerge = async () => {
    const target = mergeTarget.trim() || selected[0];
    if (selected.length < 2 || !target) {
      setNotice("合并需要勾选 2 个及以上实体,并指定合并后的名字。");
      return;
    }
    setNotice("正在真实合并实体(改写 LightRAG 图谱)…");
    try {
      const r = await api("admin/graph-curation/merge", { method: "POST", body: JSON.stringify({ sourceId: activeSource, sourceEntities: selected, targetEntity: target }) });
      setNotice(r.message || "已合并");
      setMergeTarget("");
      await loadDetail(activeSource, true);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "合并失败");
    }
  };

  const startEdit = (name: string, type: string, desc: string) => {
    setEditing(name);
    setEditName(name);
    setEditType(type);
    setEditDesc(desc);
  };

  const saveEdit = async () => {
    if (!editing) return;
    setNotice("正在保存实体(改写 LightRAG 图谱)…");
    try {
      const r = await api("admin/graph-curation/entity/edit", { method: "POST", body: JSON.stringify({ sourceId: activeSource, entityName: editing, newName: editName, entityType: editType, description: editDesc }) });
      setNotice(r.message || "已保存");
      setEditing(null);
      await loadDetail(activeSource, true);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "保存失败");
    }
  };

  const deleteEntity = async (name: string) => {
    setNotice(`正在删除实体「${name}」…`);
    try {
      const r = await api("admin/graph-curation/entity/delete", { method: "POST", body: JSON.stringify({ sourceId: activeSource, entityName: name }) });
      setNotice(r.message || "已删除");
      await loadDetail(activeSource, true);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "删除失败");
    }
  };

  const deleteRelation = async (src: string, target: string) => {
    setNotice(`正在删除关系「${src}→${target}」…`);
    try {
      const r = await api("admin/graph-curation/relation/delete", { method: "POST", body: JSON.stringify({ sourceId: activeSource, sourceEntity: src, targetEntity: target }) });
      setNotice(r.message || "已删除关系");
      await loadDetail(activeSource, true);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "删除失败");
    }
  };

  return (
    <AdminShell active="/admin/graph" title="关系图谱">
      <AdminPageHead
        eyebrow="关系图谱 · 可编辑工作台"
        title="直接增删改良知识图谱里的实体与关系"
        description="GraphRAG 抽取出的实体/关系会有重复、碎片、错连。这里可以合并重复实体、改名/改类型/补描述、删除噪声实体与错误关系——所有操作都真实改写 LightRAG 图谱存储,问答即时生效。"
      />
      {notice ? <p className="admin-console-notice" role="status">{notice}</p> : null}

      {sources.length === 0 ? (
        <section className="admin-panel"><p className="monitoring-empty">还没有真实入库的 GraphRAG 图谱源。先在场景里上传图谱型资料并完成入库。</p></section>
      ) : (
        <>
          <section className="admin-panel">
            <PanelHead eyebrow="选择图谱源" title="按知识库 / 场景选择要 curate 的图谱" />
            <div className="curation-source-tabs">
              {sources.map((s) => (
                <button key={s.sourceId} type="button" className={s.sourceId === activeSource ? "active" : ""} onClick={() => setActiveSource(s.sourceId)}>
                  {s.name}{s.scenarioName ? <small>{s.scenarioName}</small> : null}
                </button>
              ))}
            </div>
            {detail ? (
              <p className="curation-meta">实体 <b>{detail.entityCount}</b> · 关系 <b>{detail.relationCount}</b>{detail.duplicateNames.length ? <> · 疑似重复 <b className="curation-dup-count">{detail.duplicateNames.length}</b></> : null}</p>
            ) : null}
          </section>

          {detail && detail.duplicateNames.length > 0 ? (
            <section className="admin-panel">
              <PanelHead eyebrow="去重建议" title="疑似重复实体(勾选下方同名实体后合并)" />
              <div className="curation-dup-chips">
                {detail.duplicateNames.map((d) => <span key={d}>{d}</span>)}
              </div>
            </section>
          ) : null}

          {/* 合并操作条 */}
          <section className="admin-panel curation-merge-bar">
            <div>
              <b>已勾选 {selected.length} 个实体</b>
              {selected.length > 0 ? <small>{selected.join("、")}</small> : <small>勾选 2 个及以上要合并的实体</small>}
            </div>
            <input type="text" placeholder={`合并后名字(默认「${selected[0] ?? ""}」)`} value={mergeTarget} onChange={(e) => setMergeTarget(e.target.value)} />
            <button type="button" className="curation-primary" disabled={selected.length < 2} onClick={() => setPending({ title: "合并实体", description: `将把勾选的 ${selected.length} 个实体合并为一个，原实体会被替换，确认合并？`, confirmText: "合并", run: doMerge })}>合并为一个实体</button>
          </section>

          <section className="curation-grid">
            {/* 实体列表 */}
            <section className="admin-panel">
              <PanelHead eyebrow="实体" title={`实体列表${loading ? "(加载中…)" : ""}`} />
              <div className="curation-entity-list">
                {(detail?.entities ?? []).map((e, i) => (
                  <article key={`${e.name}-${i}`} className={selected.includes(e.name) ? "is-selected" : ""}>
                    {editing === e.name ? (
                      <div className="curation-edit-form">
                        <input value={editName} onChange={(ev) => setEditName(ev.target.value)} placeholder="实体名" />
                        <input value={editType} onChange={(ev) => setEditType(ev.target.value)} placeholder="类型(organization/person/concept…)" />
                        <textarea value={editDesc} onChange={(ev) => setEditDesc(ev.target.value)} placeholder="描述" rows={2} />
                        <div className="curation-edit-actions">
                          <button type="button" className="curation-primary" onClick={saveEdit}>保存</button>
                          <button type="button" onClick={() => setEditing(null)}>取消</button>
                        </div>
                      </div>
                    ) : (
                      <>
                        <label className="curation-entity-head">
                          <input type="checkbox" checked={selected.includes(e.name)} onChange={() => toggleSelect(e.name)} />
                          <b>{e.name}</b>
                          <span className="curation-type">{e.type}</span>
                        </label>
                        {e.description ? <p>{e.description}</p> : null}
                        <div className="curation-row-actions">
                          <button type="button" onClick={() => startEdit(e.name, e.type, e.description)}>编辑</button>
                          <button type="button" className="curation-danger" onClick={() => setPending({ title: "删除实体", description: `删除后不可恢复，确认删除实体「${e.name}」吗？`, danger: true, confirmText: "删除", run: () => deleteEntity(e.name) })}>删除</button>
                        </div>
                      </>
                    )}
                  </article>
                ))}
                {!loading && (detail?.entities.length ?? 0) === 0 ? <p className="monitoring-empty">该图谱源暂无实体。</p> : null}
              </div>
            </section>

            {/* 关系列表 */}
            <section className="admin-panel">
              <PanelHead eyebrow="关系" title="关系列表" />
              <div className="curation-relation-list">
                {(detail?.relations ?? []).map((r, i) => (
                  <article key={`${r.source}-${r.target}-${i}`}>
                    <div className="curation-relation-head">
                      <b>{r.source}</b><span>→</span><b>{r.target}</b>
                    </div>
                    {r.description ? <p>{r.description}</p> : null}
                    <button type="button" className="curation-danger" onClick={() => setPending({ title: "删除关系", description: `确认删除关系「${r.source} → ${r.target}」吗？`, danger: true, confirmText: "删除", run: () => deleteRelation(r.source, r.target) })}>删除关系</button>
                  </article>
                ))}
                {!loading && (detail?.relations.length ?? 0) === 0 ? <p className="monitoring-empty">该图谱源暂无关系。</p> : null}
              </div>
            </section>
          </section>
        </>
      )}
      <ConfirmDialog
        open={!!pending}
        title={pending?.title ?? ""}
        description={pending?.description}
        danger={pending?.danger}
        confirmText={pending?.confirmText}
        onConfirm={() => { const p = pending; setPending(null); if (p) p.run(); }}
        onCancel={() => setPending(null)}
      />
    </AdminShell>
  );
}
