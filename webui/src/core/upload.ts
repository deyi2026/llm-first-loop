// 流式附件上传（对齐 DeepSeek Harness client-file-upload：Blob 走 XHR 以获得进度，
// 不在页面线程把整个文件读成 base64；服务端 /api/v1/upload/file 逐块落盘）。

import type { UploadResult } from "./types";

export interface UploadProgress {
  loaded: number;
  /** 浏览器未提供总长度时为 null（例如流式请求体）。 */
  total: number | null;
}

export interface UploadOptions {
  onProgress?: (progress: UploadProgress) => void;
  signal?: AbortSignal;
}

export interface UploadOutcome {
  status: number;
  data: UploadResult;
}

const UPLOAD_ENDPOINT = "/api/v1/upload/file";

/** 上传单个文件；失败（含网络/取消）一律以 status=0 + 中文 detail 返回，不抛异常。 */
export function uploadAttachment(file: File, options: UploadOptions = {}): Promise<UploadOutcome> {
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", UPLOAD_ENDPOINT);
    xhr.upload.onprogress = (event) => {
      options.onProgress?.({
        loaded: event.loaded,
        total: event.lengthComputable ? event.total : null,
      });
    };
    const finish = (status: number, data: UploadResult) => resolve({ status, data });
    xhr.onload = () => {
      let data: UploadResult = { status: "error", detail: "服务端返回了无法解析的响应。" };
      try {
        data = JSON.parse(xhr.responseText) as UploadResult;
      } catch {
        // 保留兜底文案：非 JSON 响应不得被当成成功。
      }
      finish(xhr.status, data);
    };
    xhr.onerror = () => finish(0, { status: "error", detail: "网络连接失败，附件未上传。" });
    xhr.onabort = () => finish(0, { status: "error", detail: "上传已取消。" });
    if (options.signal) {
      if (options.signal.aborted) {
        xhr.abort();
        return;
      }
      options.signal.addEventListener("abort", () => xhr.abort(), { once: true });
    }
    const form = new FormData();
    form.append("file", file, file.name);
    xhr.send(form);
  });
}

