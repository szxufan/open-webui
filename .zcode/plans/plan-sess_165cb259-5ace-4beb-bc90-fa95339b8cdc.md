## Context

当前记忆只有“账号 + 当前分组”和“仅当前分组”两种模式：不读取父分组，没有会话专属长期记忆，会话也不能独立覆盖设置。此次改为**按来源独立选择**：账号、各级父分组、当前分组、当前会话分别控制；上级只提供默认值，不对下级形成继承截断。所有现有及新建分组、会话统一采用新默认：**仅开启当前会话记忆**。已有记忆记录保留，但默认不再跨会话读取。

## 行为契约

- 新默认：账号 `关`、每个分组来源 `关`、当前会话 `开`；自动写入目标默认为当前会话。
- 会话可分别覆盖每个来源，并可恢复上级默认值。上级修改默认值只影响未显式覆盖该来源的会话。
- 自动新增记忆的目标可选择当前会话、当前分组、任一级父分组或账号，但只能选择已启用且当前可访问的来源。目标失效时优先回退当前会话；当前会话也关闭则禁止自动新增，绝不静默扩大到其他范围。
- 会话记忆绑定 `chat_id`，移动分组后仍跟随原会话；其他会话不能读取。
- 跨会话搜索使用同一策略：仅会话级时不提供 `search_chats/view_chat`；分组来源只开放该分组直接包含的历史会话，账号来源开放账号范围内搜索。仍排除当前会话、内部会话及他人会话。
- 管理员 `memories.enable`、用户权限和模型 memory capability 仍是硬门槛，不能被分组或会话覆盖。

## 实施方案

### 1. 数据模型与默认策略

- 在 `backend/open_webui/models/memories.py` 为 `Memory`/`MemoryModel` 增加可空 `chat_id` 和 `(user_id, chat_id)` 索引；账号、分组、会话三种记录通过 `folder_id`、`chat_id` 明确区分，去重和向量 metadata 同时纳入新字段。
- 新增 Alembic migration，只增加会话作用域字段和索引，不删除、不迁移现有账号/分组记忆。
- 使用新字段保存策略，避免改变旧字段类型：
  - 用户 `settings.ui.memory_policy`：账号默认开关、会话默认开关、默认写入目标。
  - `folder.data.memory_policy`：该分组作为来源时的默认开关，默认关闭。
  - `chat.chat.memory_policy`：各来源的可选覆盖值及写入目标；未覆盖项实时使用上级默认值。
- 新策略不再使用旧 `$settings.memory` 和 `folder.data.memory` 决定读取范围，因此所有现有会话自然切换到“仅会话级”；旧数据可保留作兼容，不参与新判定。

### 2. 后端统一策略解析与强制执行

- 在 `backend/open_webui/utils/memory.py` 建立唯一 `MemoryPolicy` resolver，复用 `get_memory_folder()` 的会话定位，并参照 `get_folder_system_prompt()` 实现根到叶的分组链遍历、访问校验和 `seen_ids` 循环保护。
- resolver 输出账号是否可见、有序可见分组 ID、会话 ID、有效写入目标及可搜索历史范围。已保存会话以数据库中的 `Chat.folder_id` 和 `chat.chat.memory_policy` 为准；临时/新会话的请求值必须经同一校验，不能伪造其他分组来源。
- 将 `Memories.get_chat_memories()` 改为按 resolver 结果组合 `account / folder_id IN (...) / chat_id` 条件，始终保留 `user_id` 隔离；兄弟、子级和未选中的父级分组均不可见。没有可见记忆时跳过向量查询，并继续用 `visible_ids` 过滤向量结果。
- 在 `recall_memories()` 中分别标注账号、具体分组和会话记忆；在 `middleware.py` 的 legacy 注入与 native `preload_memory()` 两条路径共用策略。历史保存的 `recall_memories` 隐藏结果也按当前来源过滤，旧格式在默认关闭账号/分组后不得继续回放。
- `routers/memories.py` 的聊天工具接口统一使用 resolver：新增记录写入用户选择的目标；replace/move/remove 只能操作当前可见记忆。手动管理 API 仍可管理本人全部记忆，避免被隐藏的已有数据无法维护。
- `review_memory_after_turn()` 在任务调度和最终写库前都重新解析策略；`main.py` 的懒创建会话及 `automations.py` 也走同一 resolver，不能只看客户端 `features.memory`。
- `utils/tools.py` 仅在至少一个来源可用时注入 memory 工具，仅在存在跨会话来源时注入 chats 工具；`tools/builtin.py` 的 `search_chats/view_chat` 使用 resolver 生成的历史范围条件。

### 3. 会话与分组生命周期

- 在 `models/chats.py`、`routers/chats.py` 的单个、批量、内部子会话及分组删除路径中，同步删除对应 `chat_id` 的记忆和向量；保留会话的文件夹删除操作不能误删其会话记忆。
- 移动会话时保留会话记忆及仍有效的来源覆盖，移除不再位于新祖先链中的分组覆盖；写入目标失效按上述规则安全回退。
- fork/clone/import 不复制原会话的 Memory 行或会话专属召回输出；新会话拥有自己的记忆空间。共享场景继续以 `user_id + chat_id` 双重隔离。

### 4. 前端设置与会话控制

- `Personalization.svelte`：将旧单一开关改为“新会话默认来源”，提供账号、会话开关及默认写入目标；保存到新的 `memory_policy`，记忆列表增加来源/所属会话标识。
- `FolderMemories.svelte`：将二选一下拉替换为“新会话默认使用此分组记忆”开关，保留该分组记忆的手动增删改，并同步 folder store、selectedFolder 和详情缓存。
- 新增独立的会话记忆控制组件，接入 `Controls.svelte` / `ModelControls.svelte`：按根到叶顺序列出账号、父分组、当前分组、当前会话，每项显示有效默认值、允许覆盖和恢复默认；提供写入目标选择及当前会话记忆的增删改。权限不足或共享只读时禁用编辑。
- 在 `Chat.svelte` 统一维护 `memory_policy`，覆盖加载、显式创建、后端懒创建、临时会话保存、草稿及嵌入式会话；复用 `updateChatById()` 持久化。`getFeatures()` 只表达是否存在可用记忆，实际范围始终由后端策略决定。
- 扩展 `src/lib/apis/memories/index.ts` 和 `MemoryModal.svelte` 支持 `chat_id`；复用 `Switch`、`SettingsSelect`、`UserSettingRow`、`MemoryList` 等现有组件。
- 在 `src/lib/utils/memory.ts` 提供用于界面展示的纯策略解析函数，与后端共用同一测试矩阵；补充 `src/lib/stores/index.ts` 类型和中英文翻译。

## 验证

- 新增后端 resolver/model/tool 测试，覆盖：无配置及旧数据默认仅会话级；三级分组各来源组合；父子/兄弟/其他会话隔离；所有写入目标及失效回退；后台 review 运行中关闭开关；向量结果越权过滤；跨会话搜索范围；移动、删除、fork/clone、共享和自动化路径。
- 新增 `src/lib/utils/memory.test.ts`，覆盖默认值、覆盖/恢复默认、多级父链、循环/缺失分组、移动会话和写入目标解析。
- 运行新增 `pytest` 测试、`npm run test:frontend -- --run`、`npm run check`，并对修改的后端文件执行格式/静态检查。
- 启动前后端做端到端验证：默认会话只能读写自己的记忆；逐项开启账号、父分组和当前分组后召回及历史搜索范围随之扩大；关闭后立即停止召回且不回放旧隐藏结果；刷新后设置仍正确保存。
- 保留工作区已有的 `scripts/prepare-pyodide.js` 修改，不纳入本功能改动。