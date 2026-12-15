import { registerHooks } from "node:module";

export interface DomElementOpts {
  cls?: string;
  text?: string;
  value?: string;
  attr?: Record<string, string>;
}

export class FakeElement {
  readonly tagName: string;
  readonly children: FakeElement[] = [];
  readonly classes = new Set<string>();
  readonly attributes = new Map<string, string>();
  readonly listeners = new Map<string, Array<(event?: unknown) => void>>();
  readonly scrollIntoViewCalls: Array<unknown> = [];
  parent: FakeElement | null = null;
  textContent = "";
  value = "";
  disabled = false;
  type = "";
  selected = false;

  constructor(tagName: string) {
    this.tagName = tagName.toLowerCase();
  }

  empty(): void {
    for (const child of this.children) {
      child.parent = null;
    }
    this.children.length = 0;
    this.textContent = "";
  }

  remove(): void {
    if (!this.parent) {
      return;
    }
    const idx = this.parent.children.indexOf(this);
    if (idx !== -1) {
      this.parent.children.splice(idx, 1);
    }
    this.parent = null;
  }

  createEl(tag: string, opts?: DomElementOpts): FakeElement {
    const child = new FakeElement(tag);
    if (opts?.cls) {
      for (const part of opts.cls.split(/\s+/).filter(Boolean)) {
        child.classes.add(part);
      }
    }
    if (opts?.text !== undefined) {
      child.textContent = opts.text;
    }
    if (opts?.value !== undefined) {
      child.value = opts.value;
    }
    if (opts?.attr) {
      for (const [k, v] of Object.entries(opts.attr)) {
        child.attributes.set(k, v);
      }
    }
    child.parent = this;
    this.children.push(child);
    if (this.tagName === "select" && child.tagName === "option" && this.value === "") {
      this.value = child.value;
    }
    return child;
  }

  createDiv(opts?: DomElementOpts): FakeElement {
    return this.createEl("div", opts);
  }

  createSpan(opts?: DomElementOpts): FakeElement {
    return this.createEl("span", opts);
  }

  addClass(cls: string): void {
    for (const part of cls.split(/\s+/).filter(Boolean)) {
      this.classes.add(part);
    }
  }

  removeClass(cls: string): void {
    for (const part of cls.split(/\s+/).filter(Boolean)) {
      this.classes.delete(part);
    }
  }

  toggleClass(cls: string, force?: boolean): void {
    const shouldAdd = force ?? !this.classes.has(cls);
    if (shouldAdd) {
      this.addClass(cls);
    } else {
      this.removeClass(cls);
    }
  }

  hasClass(cls: string): boolean {
    return this.classes.has(cls);
  }

  setText(text: string): void {
    this.textContent = text;
  }

  appendText(text: string): void {
    this.textContent += text;
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, value);
  }

  addEventListener(type: string, listener: (event?: unknown) => void): void {
    const list = this.listeners.get(type) ?? [];
    list.push(listener);
    this.listeners.set(type, list);
  }

  dispatchEvent(type: string, event: unknown = {}): void {
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
  }

  click(): void {
    if (this.disabled) {
      return;
    }
    this.dispatchEvent("click", { preventDefault() {} });
  }

  scrollIntoView(options?: unknown): void {
    this.scrollIntoViewCalls.push(options ?? {});
  }

  getAllText(): string {
    const own = this.textContent;
    const childText = this.children.map((c) => c.getAllText()).join(" ");
    return [own, childText].filter((s) => s.length > 0).join(" ");
  }

  querySelectorAll(selector: string): FakeElement[] {
    const results: FakeElement[] = [];
    const visit = (node: FakeElement): void => {
      for (const child of node.children) {
        if (matchesSelector(child, selector)) {
          results.push(child);
        }
        visit(child);
      }
    };
    visit(this);
    return results;
  }

  querySelector(selector: string): FakeElement | null {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  findButtonByText(text: string): FakeElement | null {
    return (
      this.querySelectorAll("button").find(
        (btn) => btn.getAllText().trim() === text,
      ) ?? null
    );
  }
}

function matchesSelector(el: FakeElement, selector: string): boolean {
  const attrMatch = selector.match(/\[([^=\]]+)="([^"]*)"\]/);
  let rest = selector;
  if (attrMatch) {
    const [, attrName, attrVal] = attrMatch;
    if (el.getAttribute(attrName) !== attrVal) {
      return false;
    }
    rest = selector.replace(attrMatch[0], "");
  }
  if (rest.startsWith(".")) {
    return el.hasClass(rest.slice(1));
  }
  if (rest.length > 0) {
    return el.tagName === rest.toLowerCase();
  }
  return true;
}

export class FakeTFile {
  readonly path: string;
  readonly basename: string;
  readonly extension: string;

  constructor(path: string) {
    this.path = path;
    const parts = path.split("/");
    const filename = parts[parts.length - 1] ?? path;
    const dotIdx = filename.lastIndexOf(".");
    this.basename = dotIdx > 0 ? filename.slice(0, dotIdx) : filename;
    this.extension = dotIdx > 0 ? filename.slice(dotIdx + 1) : "";
  }
}

export class FakeMarkdownView {
  file: FakeTFile | null;
  constructor(file: FakeTFile | null) {
    this.file = file;
  }
}

export class FakeLeaf {
  root: unknown;
  openedFiles: Array<{ file: FakeTFile; state: unknown }> = [];
  view: unknown = null;

  constructor(root: unknown = "root") {
    this.root = root;
  }

  getRoot(): unknown {
    return this.root;
  }

  async openFile(file: FakeTFile, state?: unknown): Promise<void> {
    this.openedFiles.push({ file, state });
  }

  async setViewState(_state: unknown): Promise<void> {}
}

export interface MockNoteEntry {
  file: FakeTFile;
  frontmatter?: Record<string, unknown> | null;
  content: string;
}

export class FakeApp {
  readonly rootSplit = { kind: "rootSplit" };
  private activeFile: FakeTFile | null = null;
  private readonly notesByPath = new Map<string, MockNoteEntry>();
  private readonly workspaceListeners = new Map<string, Array<() => void>>();
  private readonly metadataListeners = new Map<
    string,
    Array<(file: FakeTFile) => void>
  >();
  private readonly mainLeaf = new FakeLeaf(this.rootSplit);
  private readonly rightLeaf = new FakeLeaf({ kind: "rightSplit" });
  private vaultName: string;

  constructor(vaultName = "gold-vault") {
    this.vaultName = vaultName;
  }

  setNote(
    path: string,
    options: {
      frontmatter?: Record<string, unknown> | null;
      content?: string;
      activate?: boolean;
    },
  ): FakeTFile {
    const file = new FakeTFile(path);
    this.notesByPath.set(path, {
      file,
      frontmatter: options.frontmatter ?? null,
      content: options.content ?? "",
    });
    if (options.activate) {
      this.setActiveNote(path);
    }
    return file;
  }

  setActiveNote(path: string | null): void {
    if (path === null) {
      this.activeFile = null;
    } else {
      const entry = this.notesByPath.get(path);
      if (!entry) {
        throw new Error(`Unknown mock note: ${path}`);
      }
      this.activeFile = entry.file;
    }
    for (const fn of this.workspaceListeners.get("active-leaf-change") ?? []) {
      fn();
    }
  }

  getOpenedFiles(): Array<{ path: string; line: number | null }> {
    return this.mainLeaf.openedFiles.map((entry) => {
      const eState = (entry.state as { eState?: { line?: number } } | undefined)
        ?.eState;
      return {
        path: entry.file.path,
        line: typeof eState?.line === "number" ? eState.line : null,
      };
    });
  }

  readonly workspace = {
    getActiveViewOfType: (_type: unknown): FakeMarkdownView | null =>
      this.activeFile && this.activeFile.extension === "md"
        ? new FakeMarkdownView(this.activeFile)
        : null,
    getActiveFile: (): FakeTFile | null => this.activeFile,
    getMostRecentLeaf: (): FakeLeaf => this.mainLeaf,
    getLeaf: (): FakeLeaf => this.mainLeaf,
    getRightLeaf: (): FakeLeaf => this.rightLeaf,
    getLeavesOfType: (): FakeLeaf[] => (this.rightLeaf.view ? [this.rightLeaf] : []),
    revealLeaf: async (): Promise<void> => {},
    on: (event: string, cb: () => void) => {
      const list = this.workspaceListeners.get(event) ?? [];
      list.push(cb);
      this.workspaceListeners.set(event, list);
      return { event, cb };
    },
    offref: () => {},
  };

  readonly metadataCache = {
    getFileCache: (file: FakeTFile) => {
      const entry = this.notesByPath.get(file.path);
      return entry ? { frontmatter: entry.frontmatter ?? undefined } : null;
    },
    on: (event: string, cb: (file: FakeTFile) => void) => {
      const list = this.metadataListeners.get(event) ?? [];
      list.push(cb);
      this.metadataListeners.set(event, list);
      return { event, cb };
    },
    offref: () => {},
  };

  readonly vault = {
    getName: (): string => this.vaultName,
    getAbstractFileByPath: (path: string): FakeTFile | null =>
      this.notesByPath.get(path)?.file ?? null,
    cachedRead: async (file: FakeTFile): Promise<string> =>
      this.notesByPath.get(file.path)?.content ?? "",
  };
}

export const recordedNotices: string[] = [];

export type RequestUrlHandler = (req: {
  url: string;
  method?: string;
  headers?: Record<string, string>;
  body?: string;
  throw?: boolean;
}) => Promise<{ status: number; text: string; json?: unknown }>;

let activeRequestUrlHandler: RequestUrlHandler = async () => {
  throw new Error("No mock requestUrl handler configured");
};

export function setMockRequestUrlHandler(handler: RequestUrlHandler): void {
  activeRequestUrlHandler = handler;
}

class MockItemView {
  app: FakeApp;
  leaf: FakeLeaf;
  contentEl = new FakeElement("div");

  constructor(leaf: FakeLeaf) {
    this.leaf = leaf;
    this.app = new FakeApp();
  }

  registerEvent(_ref: unknown): void {}
}

class MockModal {
  app: FakeApp;
  contentEl = new FakeElement("div");
  constructor(app: FakeApp) {
    this.app = app;
  }
  open(): void {}
  close(): void {}
}

class MockPlugin {
  app: FakeApp;
  constructor(app: FakeApp) {
    this.app = app;
  }
  async loadData(): Promise<unknown> {
    return null;
  }
  async saveData(_data: unknown): Promise<void> {}
  addSettingTab(): void {}
  registerView(): void {}
  addRibbonIcon(): void {}
  addCommand(): void {}
}

class MockTextComponent {
  inputEl = new FakeElement("input");
  private onChangeCb?: (val: string) => void;

  setPlaceholder(val: string): this {
    this.inputEl.setAttribute("placeholder", val);
    return this;
  }
  setValue(val: string): this {
    this.inputEl.value = val;
    return this;
  }
  getValue(): string {
    return this.inputEl.value;
  }
  onChange(cb: (val: string) => void): this {
    this.onChangeCb = cb;
    return this;
  }
  triggerInput(val: string): void {
    this.inputEl.value = val;
    this.onChangeCb?.(val);
  }
}

class MockSetting {
  readonly textComponents: MockTextComponent[] = [];
  constructor(_containerEl: FakeElement) {}
  setName(_name: string): this {
    return this;
  }
  setDesc(_desc: string): this {
    return this;
  }
  addText(cb: (text: MockTextComponent) => void): this {
    const comp = new MockTextComponent();
    this.textComponents.push(comp);
    cb(comp);
    return this;
  }
}

class MockPluginSettingTab {
  app: FakeApp;
  plugin: unknown;
  containerEl = new FakeElement("div");
  constructor(app: FakeApp, plugin: unknown) {
    this.app = app;
    this.plugin = plugin;
  }
}

class MockNotice {
  constructor(message: string) {
    recordedNotices.push(message);
  }
}

if (typeof (globalThis as Record<string, unknown>).HTMLElement === "undefined") {
  (globalThis as Record<string, unknown>).HTMLElement = FakeElement;
}

(globalThis as Record<string, unknown>).__opsbrainObsidianMock = {
  ItemView: MockItemView,
  MarkdownView: FakeMarkdownView,
  Modal: MockModal,
  Notice: MockNotice,
  Plugin: MockPlugin,
  PluginSettingTab: MockPluginSettingTab,
  Setting: MockSetting,
  TFile: FakeTFile,
  setIcon: (el: FakeElement, icon: string) => {
    el.setAttribute("data-icon", icon);
  },
  requestUrl: (req: Parameters<RequestUrlHandler>[0]) =>
    activeRequestUrlHandler(req),
};

let hookInstalled = false;

export function installObsidianMock(): void {
  if (hookInstalled) {
    return;
  }
  hookInstalled = true;
  registerHooks({
    resolve(specifier, context, nextResolve) {
      if (specifier === "obsidian") {
        return { shortCircuit: true, url: "opsbrain-mock:obsidian" };
      }
      return nextResolve(specifier, context);
    },
    load(url, context, nextLoad) {
      if (url === "opsbrain-mock:obsidian") {
        return {
          shortCircuit: true,
          format: "module",
          source: `
            const m = globalThis.__opsbrainObsidianMock;
            export const ItemView = m.ItemView;
            export const MarkdownView = m.MarkdownView;
            export const Modal = m.Modal;
            export const Notice = m.Notice;
            export const Plugin = m.Plugin;
            export const PluginSettingTab = m.PluginSettingTab;
            export const Setting = m.Setting;
            export const TFile = m.TFile;
            export const setIcon = m.setIcon;
            export const requestUrl = m.requestUrl;
          `,
        };
      }
      return nextLoad(url, context);
    },
  });
}
