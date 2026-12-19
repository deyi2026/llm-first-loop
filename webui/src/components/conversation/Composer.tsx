// Web V2：输入区（对齐 DSH composer：
// 文本域自动增高 / Enter 发送 Shift+Enter 换行 / 发送·停止切换 / 附件图片预览
// / “/” 命令面板（匹配+选项+应用中）/ 模型选择下拉）

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { zh, queueZh } from "../../i18n/zh";
import { sendMessage, stopStreaming, useConversation, conversationStore, enqueueQueueTurn } from "../../core/conversation";
import { MODEL_CATALOG_CHANGED_EVENT, fetchModels, type ModelCatalog } from "../../core/chat";
import { uploadAttachment } from "../../core/upload";
import { sessionStore, useCurrentSessionId } from "../../core/stores";
import { useCapabilities } from "../../core/capabilities";
import { InsertMenu } from "./InsertMenu";
import { ModelControls } from "./ModelControls";
import type { ComposerAttachment } from "./composerTypes";
import { DictationButton } from "./DictationButton";
import { RealtimeVoiceBar } from "./realtime/RealtimeVoiceBar";
import { useRealtimeVoice } from "../../core/realtime/useRealtimeVoice";

const LONG_PASTE_ATTACHMENT_CHARS = 20_000;
const COMPOSER_MAX_HEIGHT_PX = 420;
const COMPOSER_MIN_DYNAMIC_HEIGHT_PX = 120;

function composerMaxHeight(): number {
  if (typeof window === "undefined") return COMPOSER_MAX_HEIGHT_PX;
  const viewportHeight = window.visualViewport?.height ?? window.innerHeight;
  return Math.min(
    COMPOSER_MAX_HEIGHT_PX,
    Math.max(COMPOSER_MIN_DYNAMIC_HEIGHT_PX, Math.floor(viewportHeight * 0.4))
  );
}

function pastedTextFilename(): string {
  return `pasted-text-${Date.now()}.txt`;
}

function newAttachmentId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `att-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

interface CommandOption {
  label: string;
  run: () => void;
}

interface CommandDef {
  name: string;
  desc: string;
  /** 同步选项（如 /model 目录）；渲染期随状态自动刷新 */
  options?: () => CommandOption[];
  run: (arg: string) => void;
}

export function Composer() {
  const caps = useCapabilities();
  const conv = useConversation();
  // 实时语音（M1 客户端闭环）：终稿复用既有 sendMessage 提交；降级提示走 composer hint。
  // 回调闭包在渲染后才触发，flashHint（下方 const）此时已完成赋值。
  // P2-9：sessionId 用既有 useCurrentSessionId hook 响应式订阅（切换会话即生效，
  // 下次 enable() 的 POST 体带新 id）；无会话传 null——不再伪造 "local"：
  // 语音仍可用（hook 内部生成一次性临时 id），视觉共享被禁用并给可见提示；
  // 空串（/new 后）与 null 同义，与 sendMessage 的空串归一约定一致。
  const currentSessionId = useCurrentSessionId();
  const realtime = useRealtimeVoice({
    sessionId: currentSessionId || null,
    onCommittedTranscript: (transcript) => {
      const trimmed = transcript.trim();
      if (!trimmed) return; // 空终稿由 onNotice 提示，不伪造用户消息
      if (conversationStore.getState().streaming || conversationStore.getState().backgroundRunning) {
        // 回复进行中：不并发提交（sendMessage 与 streaming 状态互斥）；终稿回填输入框待用户发送
        setText((current) => (current ? `${current}\n${trimmed}` : trimmed));
        flashHint("助手正在回复，语音终稿已填入输入框（回复结束后手动发送）");
        return;
      }
      void sendMessage(trimmed, []);
    },
    onNotice: (message) => flashHint(message),
  });
  const [text, setText] = useState("");
  const [attachments, setAttachments] = useState<ComposerAttachment[]>([]);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [cmdMatch, setCmdMatch] = useState<CommandDef[]>([]);
  const [cmdOptions, setCmdOptions] = useState<CommandOption[]>([]);
  const [models, setModels] = useState<string[]>([]);
  const [modelCatalog, setModelCatalog] = useState<ModelCatalog>({ models: [], current: null, catalog: [] });
  const [dragActive, setDragActive] = useState(false);
  // 模型列表 ref：命令 options 闭包始终读最新值（cmdMatch 旧闭包竞态修复）
  const modelsRef = useRef<string[]>([]);
  const [hint, setHint] = useState("");
  const hintTimer = useRef<number | null>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);

  const flashHint = (msg: string) => {
    setHint(msg);
    if (hintTimer.current) window.clearTimeout(hintTimer.current);
    hintTimer.current = window.setTimeout(() => setHint(""), 2500);
  };

  // 模型目录（下拉与 /model 命令共用；provider admin 热变更后同步刷新）。
  useEffect(() => {
    let active = true;
    const loadModelCatalog = async () => {
      const catalog = await fetchModels();
      if (!active) return;
      modelsRef.current = catalog.models;
      setModels(catalog.models);
      setModelCatalog(catalog);
      // current 是 session/runtime 事实；只在前端尚无选择时初始化，热刷新绝不
      // 自动覆盖已有 session/model state（包括 current_available=false 的 stale 选择）。
      if (catalog.current && !sessionStore.getState().model) sessionStore.setModel(catalog.current);
    };
    const onCatalogChanged = () => { void loadModelCatalog(); };
    void loadModelCatalog();
    window.addEventListener(MODEL_CATALOG_CHANGED_EVENT, onCatalogChanged);
    return () => {
      active = false;
      window.removeEventListener(MODEL_CATALOG_CHANGED_EVENT, onCatalogChanged);
    };
  }, []);

  // models 到达/变更时刷新命令选项（修复竞态：先输入 /model、选项后到）
  useEffect(() => {
    modelsRef.current = models;
    if (cmdOpen && cmdMatch.length === 1 && cmdMatch[0].options) {
      setCmdOptions(cmdMatch[0].options());
    }
  }, [models, cmdOpen]);

  const commands: CommandDef[] = useMemo(
    () => [
      {
        name: "new",
        desc: "新建会话",
        run: () => {
          // 2026-08-19 修复跳回旧会话: 不再 reload（reload 丢内存态，加载后 SSE 同步
          // 会把 currentSessionId 回填为最近/共享会话）——与 Sidebar.handleNew 对齐
          sessionStore.setCurrentSession("");
          sessionStore.setNewSessionPending(true);
          conversationStore.setState({
            messages: [],
            hasMoreHistory: false,
            loadedHistoryCount: 0,
            streamStartedAt: null,
          });
          // 草稿 key 随 currentSessionId 变为 "lfl-draft-new"——若不清除，草稿恢复
          // effect 会把刚输入的命令文本（如 "/new"）恢复回来（stage2 测试实证）
          localStorage.removeItem("lfl-draft-new");
        },
      },
      {
        name: "clear",
        desc: "清除上下文（下一条消息进入全新会话）",
        run: () => {
          sessionStore.setCurrentSession("");
          sessionStore.setNewSessionPending(true);
          conversationStore.setState({
            messages: [],
            hasMoreHistory: false,
            loadedHistoryCount: 0,
            streamStartedAt: null,
          });
          localStorage.removeItem("lfl-draft-new");
        },
      },
      {
        name: "model",
        desc: "选择模型（当前请求生效）",
        options: () =>
          modelsRef.current.map((m) => ({
            label: m,
            run: () => {
              sessionStore.selectModel(m);
              flashHint(`已选择模型：${m}（当前请求生效）`);
            },
          })),
        run: (arg) => {
          if (arg) {
            sessionStore.selectModel(arg);
            flashHint(`已选择模型：${arg}（当前请求生效）`);
          }
        },
      },
    ],
    [models]
  );

  // 对齐 DSH：刷新/切换会话时输入草稿保留不丢失（按会话存 localStorage）
  const draftKey = `lfl-draft-${currentSessionId || "new"}`;
  const restoringDraft = useRef(false);
  const attachmentDrafts = useRef(new Map<string, ComposerAttachment[]>());
  const attachmentOwner = useRef(draftKey);
  const latestAttachments = useRef(attachments);
  latestAttachments.current = attachments;
  useEffect(() => {
    restoringDraft.current = true;
    setText(localStorage.getItem(draftKey) ?? "");
    attachmentDrafts.current.set(attachmentOwner.current, latestAttachments.current);
    attachmentOwner.current = draftKey;
    setAttachments(attachmentDrafts.current.get(draftKey) ?? []);
    setCmdOpen(false);
  }, [draftKey]);
  useEffect(() => {
    if (restoringDraft.current) {
      restoringDraft.current = false;
      return;
    }
    localStorage.setItem(draftKey, text);
  }, [draftKey, text]);

  useEffect(() => {
    const prefill = conv.composerPrefill;
    if (!prefill) return;
    // “撤回编辑”必须保留用户此刻已有草稿；正文按现有草稿→撤回内容顺序合并，
    // 附件按 opaque ref 去重，不覆盖正在编辑的附件集合。
    setText((current) => {
      const restored = prefill.text || "";
      if (!restored) return current;
      if (!current) return restored;
      return `${current}${current.endsWith("\n") ? "" : "\n"}${restored}`;
    });
    setAttachments((current) => {
      const knownRefs = new Set(
        current.map((item) => item.attachment_ref).filter((ref): ref is string => Boolean(ref))
      );
      const restored = prefill.attachments
        .filter((item) => !knownRefs.has(item.ref))
        .map((item) => ({
        id: newAttachmentId(),
        filename: item.filename,
        result_text: "",
        status: "ok" as const,
        attachment_ref: item.ref,
        content_type: item.content_type,
        size_bytes: item.size_bytes,
        sha256: item.sha256,
        }));
      return [...current, ...restored];
    });
    conversationStore.setState({ composerPrefill: null });
    window.setTimeout(() => taRef.current?.focus(), 0);
  }, [conv.composerPrefill]);

  const autoGrow = useCallback(() => {
    const el = taRef.current;
    if (!el) return;
    if (!el.value) {
      // 空内容 → 清除内联高度，恢复 CSS 默认（scrollHeight 含 padding 不等于默认行高）
      el.style.height = "";
      return;
    }
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, composerMaxHeight()) + "px";
  }, []);

  // text 变化（含发送/命令清空）后按渲染结果复位高度——
  // 发送后 setText("") 是异步渲染，若在 doSend 内同步调 autoGrow 会读到旧 scrollHeight
  useEffect(() => {
    autoGrow();
  }, [text, autoGrow]);

  // 移动软键盘主要改变 visual viewport；若只在文本变化时重算，键盘弹出后
  // textarea 会保留布局视口高度并挤占可见区。窗口/visualViewport 变化都重算。
  useEffect(() => {
    const onViewportResize = () => autoGrow();
    window.addEventListener("resize", onViewportResize);
    window.visualViewport?.addEventListener("resize", onViewportResize);
    return () => {
      window.removeEventListener("resize", onViewportResize);
      window.visualViewport?.removeEventListener("resize", onViewportResize);
    };
  }, [autoGrow]);

  // 输入法兼容（用户 2026-08-17 需求）：中文输入法组合/候选选择期间回车不发送——
  // 第一次回车=选候选字母，第二次回车（组合结束）才发送。
  // 增强（2026-08-18 用户反馈再失效）：部分输入法候选选择时先结束组合再发 Enter
  // （isComposing 已 false）→ 加"组合刚结束（400ms 内）的回车也不发送"窗口。
  const composingRef = useRef(false);
  const lastCompEndRef = useRef(0);

  useEffect(() => {
    const ta = taRef.current;
    if (!ta) return;
    const onStart = () => {
      composingRef.current = true;
    };
    const onEnd = () => {
      composingRef.current = false;
      lastCompEndRef.current = Date.now();
    };
    ta.addEventListener("compositionstart", onStart);
    ta.addEventListener("compositionend", onEnd);
    return () => {
      ta.removeEventListener("compositionstart", onStart);
      ta.removeEventListener("compositionend", onEnd);
    };
  }, []);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // Cmd/Ctrl+Enter：流式生成中 → 普通排队；真“立即插入”由队列项按钮显式触发。
    // 必须在普通 Enter 分支之前判断（普通分支条件会先命中同为 Enter 的组合键）
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      // IME 保护同普通 Enter：组合中（含候选选择）回车交给输入法
      if (composingRef.current || e.nativeEvent.isComposing) return;
      if (Date.now() - lastCompEndRef.current < 400) return;
      e.preventDefault();
      if (conv.streaming) {
        const trimmed = text.trim();
        const hasSendable = attachments.some((a) => a.status === "ok");
        const hasUnready = attachments.some((a) => a.status !== "ok");
        if (hasUnready) {
          flashHint("有附件仍在处理或处理失败；请等待完成或移除后再排队。");
          return;
        }
        if (!trimmed && !hasSendable) {
          flashHint("没有可排队的内容。要插入当前推理，请明确点击队列中的「立即插入」；插入后无法撤回。");
          return;
        }
        // 乐观清空（与 doSend 一致：让用户确认"已接受"）；失败再回填
        const snapshotText = text;
        const snapshotSession = currentSessionId;
        const snapshotDraftKey = draftKey;
        const snapshotAttachments = attachments;
        setText("");
        setAttachments([]);
        setCmdOpen(false);
        void enqueueQueueTurn(snapshotText, snapshotAttachments).then((r) => {
          if (!r.ok) {
            flashHint(r.detail ?? "排队失败，请稍后重试");
            if (sessionStore.getState().currentSessionId !== snapshotSession) {
              const saved = localStorage.getItem(snapshotDraftKey) || "";
              localStorage.setItem(snapshotDraftKey, saved ? `${saved}
${snapshotText}` : snapshotText);
              attachmentDrafts.current.set(snapshotDraftKey, [
                ...(attachmentDrafts.current.get(snapshotDraftKey) ?? []), ...snapshotAttachments,
              ]);
              return;
            }
            setText((current) => current ? `${current}
${snapshotText}` : snapshotText);
            setAttachments((current) => [...current, ...snapshotAttachments]);
          }
        });
      } else {
        // 非流式：与普通发送等价（快捷键语义一致性）
        void doSend();
      }
      return;
    }
    if (e.key === "Enter" && !e.shiftKey && !e.metaKey && !e.ctrlKey) {
      // 输入法组合中（含候选选择）：回车交给输入法选候选，不发送
      if (composingRef.current || e.nativeEvent.isComposing) return;
      // 组合刚结束（候选确认的回车，≤400ms）：本次回车=选候选——不发送（下次回车才发送）
      if (Date.now() - lastCompEndRef.current < 400) return;
      e.preventDefault();
      void doSend();
    } else if (e.key === "Escape" && cmdOpen) {
      setCmdOpen(false);
    }
  };

  const onTextChange = (v: string) => {
    setText(v); // 高度自适应由 useEffect([text]) 统一处理
    if (v.startsWith("/") && !v.includes(" ")) {
      const q = v.slice(1).toLowerCase();
      const matches = commands.filter((c) => c.name.startsWith(q));
      setCmdMatch(matches);
      setCmdOpen(matches.length > 0);
      setCmdOptions(matches.length === 1 && matches[0].options ? matches[0].options() : []);
    } else {
      setCmdOpen(false);
    }
  };

  const doSend = async () => {
    const trimmed = text.trim();
    // 纯附件发送只允许已有成功识别内容的附件。pending/degraded/error 是 UI 事实，
    // 不应被程序改写成 user prose，也不能制造空 message 请求。
    const hasSendableAttachment = attachments.some((a) => a.status === "ok");
    const hasUnreadyAttachment = attachments.some((a) => a.status !== "ok");
    if (hasUnreadyAttachment) {
      flashHint("有附件仍在处理或处理失败；请等待完成或移除后再发送。");
      return;
    }
    if ((!trimmed && !hasSendableAttachment) || conv.streaming) return;
    // 命令分支（纯前端，对齐 M39）
    if (trimmed.startsWith("/")) {
      const [name, ...rest] = trimmed.slice(1).split(/\s+/);
      const cmd = commands.find((c) => c.name === name);
      if (cmd) {
        cmd.run(rest.join(" "));
        setText(""); // 高度复位由 useEffect([text]) 处理
        setCmdOpen(false);
        return;
      }
    }
    // 乐观 UI（2026-08-15 现场反馈）：发送即清空输入与附件——
    // 流式完成前文字留在框里会让人以为"没发出去/没反馈"
    setText(""); // 高度复位由 useEffect([text]) 处理
    setAttachments([]);
    setCmdOpen(false);
    await sendMessage(trimmed, attachments);
  };

  const addExistingAttachment = (attachment: Omit<ComposerAttachment, "id">) => {
    setAttachments((prev) => {
      if (attachment.attachment_ref && prev.some((item) => item.attachment_ref === attachment.attachment_ref)) {
        flashHint("该附件已经加入当前消息。");
        return prev;
      }
      return [...prev, { ...attachment, id: newAttachmentId() }];
    });
  };

  // 图片预览用 object URL（大图不再整读成 data URL）；移除/卸载时显式回收。
  const previewUrls = useRef(new Set<string>());
  const createPreviewUrl = (file: File): string | undefined => {
    if (!file.type.startsWith("image/") || typeof URL.createObjectURL !== "function") return undefined;
    const url = URL.createObjectURL(file);
    previewUrls.current.add(url);
    return url;
  };
  const revokePreviewUrl = (url?: string) => {
    if (!url || !url.startsWith("blob:")) return;
    URL.revokeObjectURL(url);
    previewUrls.current.delete(url);
  };
  useEffect(
    () => () => {
      previewUrls.current.forEach((url) => URL.revokeObjectURL(url));
      previewUrls.current.clear();
    },
    []
  );

  const removeAttachment = (id: string) => {
    revokePreviewUrl(attachments.find((item) => item.id === id)?.preview);
    setAttachments((prev) => prev.filter((item) => item.id !== id));
  };

  const processFile = async (file: File, options?: { restorableText?: string }) => {
    const id = newAttachmentId();
    setAttachments((prev) => [
      ...prev,
      {
        id,
        filename: file.name,
        result_text: "",
        preview: createPreviewUrl(file),
        status: "pending",
        size_bytes: file.size,
        restorable_text: options?.restorableText,
      },
    ]);
    try {
      // 流式上传：字节不经过页面内存的 base64 副本；大小与类型准入由服务端裁决。
      const { status, data } = await uploadAttachment(file, {
        onProgress: ({ loaded, total }) => {
          if (!total) return;
          const percent = Math.min(100, Math.round((loaded / total) * 100));
          setAttachments((prev) =>
            prev.map((item) => (item.id === id ? { ...item, progress: percent } : item))
          );
        },
      });
      const serverStatus = data.status;
      const hasRef = typeof data.attachment_ref === "string" && data.attachment_ref.length > 0;
      const nextStatus: ComposerAttachment["status"] =
        status === 200 && serverStatus === "ok" && hasRef
          ? "ok"
          : status === 200 && serverStatus === "degraded" && hasRef
            ? "degraded"
            : "error";
      setAttachments((prev) =>
        prev.map((item) =>
          item.id === id
            ? {
                ...item,
                result_text: data.result_text ?? "",
                status: nextStatus,
                progress: undefined,
                detail:
                  status === 0
                    ? data.detail ?? "网络连接失败，附件未上传。"
                    : nextStatus === "error" && !hasRef
                      ? data.detail ?? "服务端未返回可验证的附件引用。"
                      : data.detail,
                attachment_ref: data.attachment_ref,
                content_type: data.content_type,
                size_bytes: data.size_bytes ?? file.size,
                sha256: data.sha256,
              }
            : item
        )
      );
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      setAttachments((prev) =>
        prev.map((item) =>
          item.id === id
            ? { ...item, status: "error", progress: undefined, detail: `读取/上传失败：${detail}` }
            : item
        )
      );
    }
  };

  const queueFiles = (files: File[]) => {
    for (const file of files) void processFile(file);
  };

  const queueLongPaste = (pastedText: string) => {
    const file = new File([pastedText], pastedTextFilename(), { type: "text/plain" });
    void processFile(file, { restorableText: pastedText });
    flashHint(`内容较长（${pastedText.length.toLocaleString()} 字符），已作为文本附件添加（原文未修改）。`);
  };

  const restoreAttachmentText = (attachment: ComposerAttachment) => {
    const restored = attachment.restorable_text;
    if (!restored) return;
    const textarea = taRef.current;
    const start = textarea?.selectionStart ?? text.length;
    const end = textarea?.selectionEnd ?? start;
    setText((current) => `${current.slice(0, start)}${restored}${current.slice(end)}`);
    removeAttachment(attachment.id);
    flashHint("已恢复到输入框，可继续修改。");
    window.setTimeout(() => {
      const current = taRef.current;
      if (!current) return;
      const caret = start + restored.length;
      current.focus();
      current.setSelectionRange(caret, caret);
    }, 0);
  };

  return (
    <div className="v2-composer" data-testid="composer">
      {attachments.length > 0 && (
        <div className="v2-attachments">
          {attachments.map((a) => {
            const statusLabel =
              a.status === "pending"
                ? a.progress !== undefined
                  ? `上传中 ${a.progress}%`
                  : "处理中…"
                : a.status === "degraded"
                  ? "降级"
                  : a.status === "error"
                    ? "失败"
                    : "";
            const showDetail = Boolean(
              a.detail && (a.status === "degraded" || a.status === "error")
            );
            return (
              <div
                key={a.id}
                className={`v2-attachment ${a.status}${showDetail ? " has-detail" : ""}`}
              >
                {a.preview ? <img src={a.preview} alt={a.filename} /> : <span>📄</span>}
                <span className="v2-attachment-copy">
                  <span className="v2-attachment-name" title={a.detail ?? ""}>
                    {a.filename}
                    {statusLabel ? `（${statusLabel}）` : ""}
                  </span>
                  {showDetail ? (
                    <span className="v2-attachment-detail" role="status">
                      {a.detail}
                    </span>
                  ) : null}
                </span>
                {a.restorable_text ? (
                  <button
                    type="button"
                    className="v2-attachment-restore"
                    onClick={() => restoreAttachmentText(a)}
                    title="把这段原文恢复到输入框"
                  >
                    恢复到输入框
                  </button>
                ) : null}
                <button
                  type="button"
                  className="v2-icon-btn"
                  onClick={() => removeAttachment(a.id)}
                  title="移除"
                  aria-label={`移除附件 ${a.filename}`}
                >
                  ✕
                </button>
              </div>
            );
          })}
        </div>
      )}
      {cmdOpen && (
        <div className="v2-cmd-popup" data-testid="cmd-popup">
          {cmdOptions.map((o, i) => (
            <button
              key={i}
              type="button"
              className="v2-cmd-item"
              onClick={() => {
                o.run();
                setCmdOpen(false);
                setCmdOptions([]);
                taRef.current?.focus();
              }}
            >
              {o.label}
            </button>
          ))}
          {cmdMatch.map((c) => (
              <button
                key={c.name}
                type="button"
                className="v2-cmd-item"
                onClick={() => {
                  if (c.options) {
                    // 有选项的命令：点击 → 展示选项（如 /model 目录，同步刷新）
                    setCmdOptions(c.options());
                  } else {
                    c.run("");
                    setText("");
                    setCmdOpen(false);
                    taRef.current?.focus();
                  }
                }}
              >
                <span className="v2-cmd-name">/{c.name}</span>
                <span className="v2-cmd-desc">{c.desc}</span>
              </button>
            ))}
        </div>
      )}
      <div
        className={`v2-composer-bar ${dragActive ? "drag-active" : ""}`}
        onDragEnter={(event) => { event.preventDefault(); setDragActive(true); }}
        onDragOver={(event) => { event.preventDefault(); setDragActive(true); }}
        onDragLeave={(event) => {
          if (event.currentTarget === event.target) setDragActive(false);
        }}
        onDrop={(event) => {
          event.preventDefault();
          setDragActive(false);
          const files = Array.from(event.dataTransfer.files ?? []);
          if (files.length) queueFiles(files);
        }}
      >
        <textarea
          ref={taRef}
          className="v2-composer-input"
          placeholder={
            conv.streaming &&
            text.trim() === "" &&
            attachments.length === 0 &&
            conv.queueItems.some((it) => it.status === "queued")
              ? queueZh.queueSteerAllPlaceholder
              : zh.composerPlaceholder
          }
          value={text}
          onChange={(e) => onTextChange(e.target.value)}
          onKeyDown={handleKeyDown}
          onPaste={(event) => {
            const files = Array.from(event.clipboardData.files ?? []);
            if (files.length) {
              event.preventDefault();
              queueFiles(files);
              return;
            }
            const pastedText = event.clipboardData.getData("text/plain");
            if (caps.attachments && pastedText.length >= LONG_PASTE_ATTACHMENT_CHARS) {
              event.preventDefault();
              queueLongPaste(pastedText);
            }
          }}
          rows={1}
          data-testid="composer-input"
        />
        {realtime.enabled && (
          <div className="v2-composer-voice-panel">
            <button type="button" className="realtime-voice-close" onClick={() => realtime.disable()} aria-label="关闭语音">× 关闭语音</button>
              <RealtimeVoiceBar
                connectionState={realtime.connectionState}
                micEnabled={realtime.micEnabled}
                modality={realtime.modality}
                chainLabel={realtime.chainLabel}
                playbackState={realtime.playbackState}
                error={realtime.error}
                onRetryConnection={() => void realtime.enable()}
                onRetryPlayback={realtime.retryPlayback}
                onPress={realtime.press}
                onRelease={realtime.release}
                onFallbackText={() => { realtime.disable(); taRef.current?.focus(); }}
                visual={realtime.visual}
                onStartShare={() => void realtime.startShare()}
                onStopShare={() => realtime.stopShare()}
                onSetVisualKind={(kind) => realtime.setVisualKind(kind)}
              />
          </div>
        )}
        <div className="v2-composer-tools">
          <div className="v2-composer-tools-left">
            {caps.attachments ? (
              <InsertMenu
                disabled={conv.streaming}
                onFiles={queueFiles}
                onAddAttachment={addExistingAttachment}
              />
            ) : null}
            <ModelControls catalog={modelCatalog} />
          </div>
          <div className="v2-composer-tools-right">
            {!realtime.enabled && (
              <button
                type="button"
                className="v2-btn"
                data-testid="realtime-enable"
                disabled={conv.streaming || realtime.modality === "screenshot_fallback"}
                title="点击开启实时语音；连接就绪后按住麦克风按钮说话"
                aria-label="开启实时语音（点击开启，连接就绪后按住说话）"
                onClick={() => void realtime.enable()}
              >
                实时语音
              </button>
            )}
            <DictationButton
              disabled={conv.streaming}
              onTranscript={(transcript) => {
                setText((value) => {
                  if (!value) return transcript;
                  return /\s$/.test(value) ? `${value}${transcript}` : `${value} ${transcript}`;
                });
                window.setTimeout(() => taRef.current?.focus(), 0);
              }}
              onError={flashHint}
            />
            {conv.streaming ? (
              <button type="button" className="v2-btn primary" onClick={stopStreaming}>
                ■ {zh.stop}
              </button>
            ) : (
              <button
                type="button"
                className="v2-btn primary"
                onClick={() => void doSend()}
                disabled={
                  conv.streaming ||
                  attachments.some((a) => a.status !== "ok") ||
                  (!text.trim() && !attachments.some((a) => a.status === "ok"))
                }
              >
                {zh.send}
              </button>
            )}
          </div>
        </div>
      </div>
      <div className="v2-composer-hint" data-testid="composer-hint">
        {hint || zh.composerHint}
      </div>
    </div>
  );
}
