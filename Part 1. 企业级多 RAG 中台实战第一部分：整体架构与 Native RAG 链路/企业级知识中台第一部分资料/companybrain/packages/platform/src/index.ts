export * from "./types";
export * from "./templates";
export * from "./demo-data";
export * from "./module-adapters";
export * from "./scenarios";
export * from "./admin-governance";
export * from "./admin-settings";
// IngestFile 在 module-adapters 与 demo-data 同名同结构（{name,text,mimeType?}），
// 显式指定一处消除 `export *` re-export 歧义（TS2308）。
export type { IngestFile } from "./module-adapters";
