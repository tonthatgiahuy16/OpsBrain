import { PluginSettingTab, Setting } from "obsidian";
import type { App, Plugin } from "obsidian";

import type { OpsBrainPluginSettings } from "./types";

export interface OpsBrainPluginWithSettings extends Plugin {
  settings: OpsBrainPluginSettings;
  savePersistedSettings(): Promise<void>;
}

export class OpsBrainSettingTab extends PluginSettingTab {
  private readonly plugin: OpsBrainPluginWithSettings;

  constructor(app: App, plugin: OpsBrainPluginWithSettings) {
    super(app, plugin);
    this.plugin = plugin;
  }

  display(): void {
    const { containerEl } = this;
    containerEl.empty();

    containerEl.createEl("h2", { text: "OpsBrain Settings" });

    new Setting(containerEl)
      .setName("API base URL")
      .setDesc("Local FastAPI base URL (e.g. http://127.0.0.1:8000).")
      .addText((text) =>
        text
          .setPlaceholder("http://127.0.0.1:8000")
          .setValue(this.plugin.settings.apiBaseUrl)
          .onChange(async (value) => {
            this.plugin.settings.apiBaseUrl = value.trim();
            await this.plugin.savePersistedSettings();
          }),
      );

    new Setting(containerEl)
      .setName("API Bearer token (session only)")
      .setDesc(
        "Kept in memory for this Obsidian session only; never saved to disk or Git.",
      )
      .addText((text) => {
        text.inputEl.type = "password";
        text
          .setPlaceholder("Paste Bearer token")
          .setValue(this.plugin.settings.apiToken)
          .onChange((value) => {
            this.plugin.settings.apiToken = value.trim();
          });
      });

    new Setting(containerEl)
      .setName("Evidence timeout (seconds)")
      .setDesc("Timeout for evidence_only queries (default 30s).")
      .addText((text) =>
        text
          .setPlaceholder("30")
          .setValue(String(this.plugin.settings.evidenceTimeoutSeconds))
          .onChange(async (value) => {
            const parsed = Number.parseInt(value, 10);
            if (Number.isFinite(parsed) && parsed > 0) {
              this.plugin.settings.evidenceTimeoutSeconds = parsed;
              await this.plugin.savePersistedSettings();
            }
          }),
      );

    new Setting(containerEl)
      .setName("Answer timeout (seconds)")
      .setDesc("Timeout for answer queries with local Ollama (default 600s).")
      .addText((text) =>
        text
          .setPlaceholder("600")
          .setValue(String(this.plugin.settings.answerTimeoutSeconds))
          .onChange(async (value) => {
            const parsed = Number.parseInt(value, 10);
            if (Number.isFinite(parsed) && parsed > 0) {
              this.plugin.settings.answerTimeoutSeconds = parsed;
              await this.plugin.savePersistedSettings();
            }
          }),
      );

    new Setting(containerEl)
      .setName("Vault name override (optional)")
      .setDesc(
        `Leave empty to match current vault name ("${this.app.vault.getName()}").`,
      )
      .addText((text) =>
        text
          .setPlaceholder(this.app.vault.getName())
          .setValue(this.plugin.settings.vaultName)
          .onChange(async (value) => {
            this.plugin.settings.vaultName = value.trim();
            await this.plugin.savePersistedSettings();
          }),
      );
  }
}
