/**
 * DesignStudio — now the shell for "Flow App Builder".
 *
 * Phase 1 changes:
 *  - Left panel is now AppTreePanel (App Builder tree: APP/DATA/AI/AUTOMATION/DEPLOY)
 *  - "Insert & Design Tools" button switches back to the original LeftToolbar + panels
 *  - TopToolbar gains mode tabs (Design/Preview/Code/Deploy) and "✦ Build with AI"
 *  - AICommandBar modal opens on "Build with AI"
 *
 * All existing Fabric.js functionality is fully preserved:
 *  - LeftToolbar (Rect/Circle/Text/…) is accessible via Insert mode
 *  - All 9 side panels (Layers/Assets/Templates/Pages/Brand/Components/Tokens/History/AI)
 *    remain available in Insert mode, unchanged
 *  - Canvas, history, keyboard shortcuts, auto-save, brand kit — all untouched
 */
import { useState, useCallback, useRef, useEffect } from "react";
import { useTranslation } from "react-i18next";
import { DesignProvider, useDesign } from "./stores/designStore";
import { useAppContext } from "../../contexts/app";
import { useToast } from "../../contexts/toast";
import { getTemplate } from "./services/templateService";
import { importPipeline } from "./core/import/ImportPipeline";
import { useFabricCanvas }           from "./hooks/useFabricCanvas";
import { useHistory }                from "./hooks/useHistory";
import { useKeyboard }               from "./hooks/useKeyboard";
import { useAutoSave }               from "./hooks/useAutoSave";
import { useBrandKit }               from "./hooks/useBrandKit";
import { CanvasView }                from "./components/Canvas/CanvasView";
import { CanvasMinimap }             from "./components/Canvas/CanvasMinimap";
import { LeftToolbar }               from "./components/Toolbar/LeftToolbar";
import { TopToolbar }                from "./components/Toolbar/TopToolbar";
import type { StudioMode }           from "./components/Toolbar/TopToolbar";
import { AppTreePanel }              from "./components/Panels/AppTreePanel";
import type { AppSection }           from "./components/Panels/AppTreePanel";
import { LayersPanel }               from "./components/Panels/LayersPanel";
import { AssetsPanel }               from "./components/Panels/AssetsPanel";
import { TemplatesPanel }            from "./components/Panels/TemplatesPanel";
import { PagesPanel }                from "./components/Panels/PagesPanel";
import { BrandKitPanel }             from "./components/Panels/BrandKitPanel";
import { ComponentsPanel }           from "./components/Panels/ComponentsPanel";
import { TokensPanel }               from "./components/Panels/TokensPanel";
import { HistoryPanel }              from "./components/Panels/HistoryPanel";
import { AIPanel }                   from "./components/Panels/AIPanel";
import { PropertiesPanel }           from "./components/Panels/PropertiesPanel";
import { ExportModal }               from "./components/Modals/ExportModal";
import { AICommandBar }              from "./components/Modals/AICommandBar";
import type { DesignProject, PanelId, Tool }        from "./types/canvas.types";
import type { Template }             from "./types/canvas.types";
import { findById, loadJSONToCanvas } from "./utils/fabricUtils";
import {
  loadProjectDesign, saveProjectDesign, describePersistenceError,
} from "./services/designPersistence";
import styles                        from "./DesignStudio.module.css";


function DesignStudioInner() {
  const { t } = useTranslation("designStudio");
  const toast = useToast();
  const { state, dispatch, setTool, setSelectedIds, setPanel } = useDesign();
  const { feedIntent, setFeedIntent, freshProjectEntry, activeProjectId } = useAppContext();
  // The project from the URL (/project/:id/design). null = personal default
  // design (flat /design route), which keeps the previous behaviour.
  const projectId = activeProjectId ?? null;
  // A fresh entry starts a new blank design on purpose, so nothing to load.
  const [loadState, setLoadState] = useState<"loading" | "ready" | "error">(freshProjectEntry ? "ready" : "loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  // Capture feedIntent at mount time to avoid re-running the effect on context changes
  const mountFeedIntentRef = useRef(freshProjectEntry ? null : feedIntent);

  // ── App Builder state ─────────────────────────────────────────────────────
  const [studioMode,       setStudioMode]       = useState<StudioMode>("design");
  const [activeSection,    setActiveSection]     = useState<AppSection | null>(null);
  const [showAICommandBar, setShowAICommandBar]  = useState(false);

  // ── Existing state ────────────────────────────────────────────────────────
  const [showExport, setShowExport] = useState(false);
  const designIdRef = useRef<string | null>(null);

  // Brand Kit lifecycle
  useBrandKit();

  // Fabric canvas
  const fabricCanvas = useFabricCanvas(
    useCallback((json: object) => {
      dispatch({ type: "UPDATE_PAGE_JSON", pageId: state.project.currentPageId, json });
    }, [dispatch, state.project.currentPageId]),
    useCallback((ids: string[]) => {
      setSelectedIds(ids);
    }, [setSelectedIds]),
  );

  const { getCanvas, addShape, addText, addImage, deleteSelected, copySelected,
          pasteClipboard, selectAll, clearSelection, setActiveTool,
          bringForward, sendBackward,
          zoomIn, zoomOut, zoomReset, getThumbnail } = fabricCanvas;

  // Load this project's latest design. Re-runs when the project in the URL
  // changes (or on "retry"). Until a load succeeds, saving stays OFF so a
  // blank canvas can never be written over the real design.
  const loadSeqRef = useRef(0);
  useEffect(() => {
    if (freshProjectEntry) return;
    const seq = ++loadSeqRef.current;
    designIdRef.current = null;
    void (async () => {
      setLoadState("loading");
      setLoadError(null);
      try {
        const result = await loadProjectDesign(projectId);
        if (seq !== loadSeqRef.current) return; // a newer project/retry won
        const fc = getCanvas();
        if (!fc) throw new Error("canvas not ready");
        if (result.kind === "found") {
          const d = result.design;
          fc.set({ width: d.width, height: d.height });
          await loadJSONToCanvas(fc, d.canvas_json ?? {});
          if (seq !== loadSeqRef.current) return;
          designIdRef.current = d.id;
        } else {
          // This project has no design yet: start blank, saved under THIS project.
          fc.clear();
        }
        setLoadState("ready");
      } catch (err) {
        if (seq !== loadSeqRef.current) return;
        setLoadError(describePersistenceError(err, "load"));
        setLoadState("error");
      }
    })();
  }, [freshProjectEntry, getCanvas, projectId, reloadToken]);

  // History
  const { saveSnapshot, undo, redo, canUndo, canRedo } = useHistory(
    getCanvas,
    useCallback((index: number, length: number) => {
      dispatch({ type: "SET_HISTORY", index, length });
    }, [dispatch]),
  );

  useEffect(() => {
    const fc = getCanvas();
    if (!fc) return;
    const handler = () => saveSnapshot("modify");
    fc.on("object:modified", handler);
    return () => { fc.off("object:modified", handler); };
  }, [getCanvas, saveSnapshot]);

  // Manual and automatic saves share one queue and the same server acknowledgement.
  const persistDesign = useCallback(async (proj: DesignProject) => {
    const page = proj.pages.find(p => p.id === proj.currentPageId);
    if (!page) throw new Error("Missing canvas page");
    const { id } = await saveProjectDesign({
      projectId,
      designId:   designIdRef.current,
      name:       proj.name,
      canvasJson: page.json ?? {},
      thumbnail:  getThumbnail(),
      width:      page.width,
      height:     page.height,
    });
    if (!id) throw new Error("Missing saved canvas ID");
    designIdRef.current = id;
  }, [getThumbnail, projectId]);

  const markSaved = useCallback(() => { setSaveError(null); dispatch({ type: "MARK_SAVED" }); }, [dispatch]);
  const reportSaveError = useCallback((err: Error) => {
    setSaveError(describePersistenceError(err, "save"));
    toast(t("shell.saveFailed"), "err");
  }, [toast, t]);
  const saveNow = useAutoSave({
    project: state.project,
    unsaved: state.unsaved,
    onSave: persistDesign,
    onSaved: markSaved,
    onError: reportSaveError,
    enabled: loadState === "ready",
  });
  // Manual save is refused until the project's design has loaded.
  const handleSave = useCallback(async () => {
    if (loadState !== "ready") {
      toast(loadError ?? "لم يكتمل تحميل التصميم بعد — لا يمكن الحفظ.", "err");
      return;
    }
    await saveNow();
  }, [loadState, loadError, saveNow, toast]);

  // Tool change handler (unchanged from original)
  const handleToolChange = useCallback((tool: Tool) => {
    setTool(tool);
    setActiveTool(tool);
    if (["rect", "circle", "triangle", "line"].includes(tool)) {
      addShape(tool);
      saveSnapshot("add shape");
      setTool("select");
      setActiveTool("select");
    } else if (tool === "text") {
      addText();
      saveSnapshot("add text");
      setTool("select");
      setActiveTool("select");
    }
  }, [setTool, setActiveTool, addShape, addText, saveSnapshot]);

  // Keyboard shortcuts
  useKeyboard({
    getCanvas,
    undo: () => void undo(),
    redo: () => void redo(),
    onToolChange: handleToolChange,
    onDelete:    () => { deleteSelected(); saveSnapshot("delete"); },
    onCopy:      copySelected,
    onPaste:     () => { pasteClipboard(); saveSnapshot("paste"); },
    onSelectAll: selectAll,
    onEscape:    clearSelection,
    onZoomIn:    zoomIn,
    onZoomOut:   zoomOut,
    onZoomReset: zoomReset,
  });

  // Template apply
  const handleApplyTemplate = useCallback(async (tpl: Template) => {
    const fc = getCanvas();
    if (!fc) return;
    fc.set({ width: tpl.width, height: tpl.height });
    await loadJSONToCanvas(fc, tpl.json);
    saveSnapshot("apply template");
  }, [getCanvas, saveSnapshot]);

  const handleApplyGeneratedDesign = useCallback(async (canvasJson: object, width: number, height: number) => {
    const fc = getCanvas();
    if (!fc) return;
    fc.set({ width, height });
    await loadJSONToCanvas(fc, canvasJson);
    saveSnapshot("ai generate design");
  }, [getCanvas, saveSnapshot]);

  // Consume feedIntent on mount — if sourceId matches a built-in template, apply it
  // instead of loading the last saved canvas
  useEffect(() => {
    const intent = mountFeedIntentRef.current;
    if (!intent?.sourceId) return;
    const tpl = getTemplate(intent.sourceId);
    if (!tpl) return;
    // Starting from a template = a NEW design in this project: cancel any
    // in-flight "load latest design" so it cannot overwrite the template.
    loadSeqRef.current++;
    designIdRef.current = null;
    setLoadError(null);
    setLoadState("ready");
    void handleApplyTemplate(tpl);
    setFeedIntent(null);
  }, [handleApplyTemplate, setFeedIntent]);

  const handleBringForward = useCallback(() => { bringForward(); saveSnapshot("bring forward"); }, [bringForward, saveSnapshot]);
  const handleSendBackward = useCallback(() => { sendBackward(); saveSnapshot("send backward"); }, [sendBackward, saveSnapshot]);

  const handleImport = useCallback(async (file: File) => {
    const fc = getCanvas();
    if (!fc) return;
    try {
      await importPipeline.import(file, fc);
      saveSnapshot("import");
    } catch {
      toast(t("topToolbar.importFailed"), "err");
    }
  }, [getCanvas, saveSnapshot, toast, t]);

  const handleInsertImage = useCallback((src: string) => {
    void addImage(src).then(() => saveSnapshot("insert image"));
  }, [addImage, saveSnapshot]);

  const handleLayerSelect = useCallback((id: string) => {
    const fc = getCanvas();
    if (!fc) return;
    const obj = findById(fc, id);
    if (obj) { fc.setActiveObject(obj); fc.renderAll(); }
  }, [getCanvas]);

  // AI app ready: store the canvas_id so we can open it
  const handleAppReady = useCallback((_appId: string, canvasId: string | null) => {
    // Phase 1: just close the modal and note the canvas_id.
    // Phase 2 will load the generated canvas JSON onto the Fabric canvas.
    if (canvasId) {
      toast(`App canvas ready (id: ${canvasId})`, "ok");
    }
    setShowAICommandBar(false);
  }, [toast]);

  const currentPage = state.project.pages.find(p => p.id === state.project.currentPageId);

  // Side-panel list for Insert mode (original set, unchanged)
  const SIDE_PANELS: { id: PanelId; label: string }[] = [
    { id: "layers",     label: t("shell.sidePanels.layers")     },
    { id: "assets",     label: t("shell.sidePanels.assets")     },
    { id: "templates",  label: t("shell.sidePanels.templates")  },
    { id: "pages",      label: t("shell.sidePanels.pages")      },
    { id: "brand",      label: t("shell.sidePanels.brand")      },
    { id: "components", label: t("shell.sidePanels.components") },
    { id: "tokens",     label: t("shell.sidePanels.tokens")     },
    { id: "history",    label: t("shell.sidePanels.history")    },
    { id: "ai",         label: t("shell.sidePanels.ai")         },
  ];

  // ── Render ────────────────────────────────────────────────────────────────
  return (
    <div className={styles.studio}>
      {(loadState !== "ready" || saveError) && (
        <div
          role={loadState === "loading" ? "status" : "alert"}
          data-testid={`design-${loadState === "ready" ? "save-error" : loadState}`}
          style={{
            padding: "8px 14px", fontSize: 13, display: "flex", gap: 12, alignItems: "center",
            background: loadState === "loading" ? "var(--bg-surface)" : "rgba(239,68,68,0.10)",
            borderBottom: "1px solid var(--b1)", color: "var(--t1)",
          }}
        >
          <span style={{ flex: 1 }}>
            {loadState === "loading" && "جارٍ تحميل تصميم هذا المشروع…"}
            {loadState === "error" && `${loadError} لم يُفتح مستند جديد مكانه، والحفظ التلقائي متوقف حتى ينجح التحميل.`}
            {loadState === "ready" && saveError && `${saveError} التغييرات لم تُحفظ بعد.`}
          </span>
          {loadState === "error" && (
            <button type="button" onClick={() => setReloadToken(n => n + 1)}>إعادة المحاولة</button>
          )}
          {loadState === "ready" && saveError && (
            <button type="button" onClick={() => void handleSave()}>إعادة الحفظ</button>
          )}
        </div>
      )}
      {/* ── Top bar (now with mode tabs + Build with AI) ─────────────────── */}
      <TopToolbar
        projectName={state.project.name}
        unsaved={state.unsaved}
        historyIndex={state.historyIndex}
        historyLength={state.historyLength}
        zoom={state.viewport.zoom}
        canUndo={canUndo()}
        canRedo={canRedo()}
        onUndo={() => void undo()}
        onRedo={() => void redo()}
        onZoomIn={zoomIn}
        onZoomOut={zoomOut}
        onZoomReset={zoomReset}
        onExport={() => setShowExport(true)}
        onSave={handleSave}
        onImport={file => void handleImport(file)}
        mode={studioMode}
        onModeChange={setStudioMode}
        onBuildWithAI={() => setShowAICommandBar(true)}
      />

      {freshProjectEntry && (
        <p className={styles.freshHint}>{t("shell.freshHint")}</p>
      )}

      <div className={styles.body}>
        {/* ── Left column: drawing tools + unified sidebar ─────────────────── */}
        <LeftToolbar activeTool={state.tool} onToolChange={handleToolChange} />
        <div className={styles.leftPanel}>

          {/* Workspace section: APP / DATA / AI / AUTOMATION / DEPLOY tree */}
          <div className={styles.workspaceSection}>
            <AppTreePanel
              activeSection={activeSection}
              onSectionChange={setActiveSection}
            />
          </div>

          {/* Design section: panel nav + panel content */}
          <div className={styles.designSection}>
            <div className={styles.sectionLabel} aria-hidden="true">
              {t("shell.designSectionLabel")}
            </div>

            {/* Vertical panel nav — each item is always visible, no mode toggle */}
            <div
              className={styles.designNav}
              role="tablist"
              aria-label={t("shell.panelTabsAriaLabel")}
            >
              {SIDE_PANELS.map(p => (
                <button
                  key={p.id}
                  role="tab"
                  aria-selected={state.activePanel === p.id}
                  className={`${styles.designNavItem} ${state.activePanel === p.id ? styles.active : ""}`}
                  onClick={() => setPanel(p.id)}
                  title={p.label}
                  aria-label={p.label}
                >
                  {/* Icon slot — Phase 3 will place SVG here */}
                  <span className={styles.navIcon} aria-hidden="true" />
                  <span className={styles.navLabel}>{p.label}</span>
                </button>
              ))}
            </div>

            {/* Active panel content */}
            <div className={styles.panelContent} role="tabpanel">
              {state.activePanel === "layers"     && (
                <LayersPanel state={state} getCanvas={getCanvas} onSelect={handleLayerSelect} />
              )}
              {state.activePanel === "assets"     && <AssetsPanel onInsert={handleInsertImage} />}
              {state.activePanel === "templates"  && (
                <TemplatesPanel onApply={tpl => void handleApplyTemplate(tpl)} />
              )}
              {state.activePanel === "pages"      && <PagesPanel />}
              {state.activePanel === "brand"      && <BrandKitPanel />}
              {state.activePanel === "components" && <ComponentsPanel getCanvas={getCanvas} />}
              {state.activePanel === "tokens"     && <TokensPanel />}
              {state.activePanel === "history"    && <HistoryPanel />}
              {state.activePanel === "ai"         && (
                <AIPanel
                  getCanvas={getCanvas}
                  onApplyDesign={(json, w, h) => void handleApplyGeneratedDesign(json, w, h)}
                />
              )}
            </div>
          </div>
        </div>

        {/* ── Canvas area (unchanged) ──────────────────────────────────────── */}
        <div className={styles.canvasArea}>
          <CanvasView fabricCanvas={fabricCanvas} state={state} />
        </div>

        {/* ── Right properties panel (unchanged) ──────────────────────────── */}
        <div className={styles.rightPanel}>
          <div
            className={styles.rightPanelHeader}
            role="heading"
            aria-level={2}
          >
            {t("shell.propertiesHeading")}
          </div>
          <PropertiesPanel
            getCanvas={getCanvas}
            selectedIds={state.selectedIds}
            onBringForward={handleBringForward}
            onSendBackward={handleSendBackward}
          />
          <div className={styles.minimapWrap}>
            <CanvasMinimap
              getCanvas={getCanvas}
              viewport={state.viewport}
              canvasWidth={currentPage?.width  ?? 1280}
              canvasHeight={currentPage?.height ?? 720}
            />
          </div>
        </div>
      </div>

      {/* ── Page strip (unchanged) ───────────────────────────────────────── */}
      <div className={styles.pageStrip} role="navigation" aria-label={t("shell.pageNavAriaLabel")}>
        {state.project.pages.map((page, idx) => (
          <button
            key={page.id}
            className={`${styles.pageThumb} ${page.id === state.project.currentPageId ? styles.activePage : ""}`}
            onClick={() => dispatch({ type: "SET_PAGE", pageId: page.id })}
            title={page.name}
            aria-label={t("shell.pageAriaLabel", { name: page.name, num: idx + 1 })}
            aria-current={page.id === state.project.currentPageId ? "page" : undefined}
          >
            {idx + 1}
          </button>
        ))}
        <button
          className={styles.addPage}
          onClick={() => dispatch({
            type: "ADD_PAGE",
            page: {
              id: `p_${Date.now()}`,
              name: t("shell.defaultPageName", { num: state.project.pages.length + 1 }),
              width: 1280, height: 720,
              backgroundColor: "#ffffff",
              json: { version: "6.6.0", objects: [] },
              thumbnail: "",
            },
          })}
          title={t("shell.addPage")}
          aria-label={t("shell.addNewPageAriaLabel")}
        >
          +
        </button>
      </div>

      {/* ── Modals ───────────────────────────────────────────────────────── */}
      {showExport && (
        <ExportModal getCanvas={getCanvas} onClose={() => setShowExport(false)} />
      )}

      {showAICommandBar && (
        <AICommandBar
          onClose={() => setShowAICommandBar(false)}
          onAppReady={handleAppReady}
        />
      )}
    </div>
  );
}

export function DesignStudio() {
  return (
    <DesignProvider>
      <DesignStudioInner />
    </DesignProvider>
  );
}
