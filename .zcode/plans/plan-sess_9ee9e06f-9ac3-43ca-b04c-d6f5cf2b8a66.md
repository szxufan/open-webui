## Context

“设置 → 个性化”中的“新增记忆写入到”（全局默认写入目标）目前下拉框只有 `当前会话` 和 `账号` 两项，但底层其实已经完整支持分组（Folder）目标：

- 类型与工具函数：`src/lib/utils/memory.ts` 已定义 `MemoryWriteTarget = 'chat' | 'account' | \`folder:${string}\``，并导出 `folderMemoryTarget(folderId)`。
- 会话级面板：`src/lib/components/chat/Controls/ChatMemory.svelte` 已经能展示并选择 `分组：{{name}}`。
- 后端：`backend/open_webui/utils/memory.py` 的 `normalize_memory_policy`、`user_memory_defaults` 和 `resolve_memory_policy` 已接受并保存 `folder:<id>` 作为默认 `write_target`；会话内生效时要求该分组在当前会话的分组链中且对应记忆来源已启用（否则按既有规则回退到当前会话，不扩大写入范围）；写入时已有 `has_folder_write_access` 写权限校验。
- 多语言：`zh-CN` 和 `en-US` 已有现成 key `settings.personal.personalization.memory.writeTarget.folder`（`分组：{{name}}` / `Folder: {{name}}`），无需新增翻译。

因此只需补齐全局设置下拉框的选项。

## Implementation Plan

仅修改 `src/lib/components/chat/Settings/Personalization.svelte`：

1. **引入工具函数与分组选项列表**
   - 从 `$lib/utils/memory` 额外引入 `folderMemoryTarget`。
   - 基于已导入的 `$folders` store（`+layout.svelte` 已加载；无分组权限/功能关闭时为空数组）派生可选分组列表：
     - 过滤掉 `write_access === false` 的共享只读分组，避免保存后实际写入触发后端 403。
     - 按名称排序，保证选项顺序稳定。

2. **在下拉框中渲染分组选项**
   - 在现有 `chat`、`account` 两个 `<option>` 后，使用 `<SettingsSelect>` 内已有的 `{#each}` 渲染 `folderOptions`：
     - `value` 为 `folderMemoryTarget(folder.id)`（即 `folder:<id>`）。
     - 文案复用 `$i18n.t('settings.personal.personalization.memory.writeTarget.folder', { name: folder.name })`。
   - 若当前已保存的 `writeTarget` 是 `folder:...` 但不在可选列表中（例如分组被删除或写权限被收回），额外渲染一个保留该值的兜底 `<option>`（名称回退为分组 ID），避免下拉框显示空白或意外丢失原值；用户手动改选时仍走现有的 `saveWriteTarget` → `saveMemoryPolicy` 保存逻辑（`saveMemoryPolicy` 已原样提交 `write_target`，无需改动保存接口）。

## Verification

1. 运行类型检查：`npm run check`（确认 `write_target` 类型收窄与 Svelte 模板无误）。
2. 运行现有记忆工具测试：`npx vitest run src/lib/utils/memory.test.ts`。
3. 前端手动端到端验证：
   - 打开“设置 → 个性化”，确认“新增记忆写入到”下拉框出现可写分组的 `分组：<名称>` 选项，且不包含只读共享分组。
   - 选择一个分组并保存，刷新页面后确认选中值仍为该分组（后端 `ui.memory_policy.write_target` 为 `folder:<id>`）。
   - 在该分组（且分组记忆已启用）下新建/打开会话，确认会话“会话记忆”面板中的写入目标默认落到该分组，新增记忆写入该 `folder_id`；在该分组链之外或分组记忆未启用的会话中，确认按既有策略安全回退，不会写到无权限分组。