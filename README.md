# 案例归因台

本地文本分类模型根据标注案例判断问题归属类别，展示判断依据，并将低置信度预测交给人工复核。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/pair.py      成对双模型对照专用接口（/api/pair）
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/pair.py     成对任务、已配对项、调用、回执、分歧报告
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 案例登记 | `case` | 案例 | 案例描述、收集渠道、收件日期 |
| 分类树 | `category` | 类别 | 类别名称、父级类别、判定说明 |
| 标注样本 | `annotation` | 标注样本 | 案例编号、标注类别、标注人员 |
| 模型版本 | `model` | 模型版本 | 版本号、训练日期、训练样本数 |
| 预测结果 | `prediction` | 预测结果 | 案例编号、预测类别、置信度 |
| 置信度规则 | `confidence` | 置信度规则 | 规则名称、最低阈值、适用类别 |
| 人工复核 | `review` | 人工复核 | 预测编号、复核人员、复核意见 |
| 纠错反馈 | `feedback` | 纠错反馈 | 预测编号、错误说明、正确类别 |
| 性能指标 | `metric` | 性能指标 | 指标名称、当前值、基线值 |
| 实体提取 | `entity` | 实体提取 | 案例编号、实体名称、实体类型 |
| 关键词映射 | `keyword` | 关键词映射 | 关键词、映射类别、权重系数 |
| 批量处理 | `batch` | 批量处理 | 任务名称、案例数量、开始时间 |
| 数据来源 | `source` | 数据来源 | 来源名称、来源类型、接入方式 |
| 导出报告 | `export` | 导出报告 | 报告名称、时间范围、包含类别 |
| 审计追踪 | `audit` | 审计追踪 | 操作时间、操作类型、操作人员 |
| 阈值配置 | `threshold` | 阈值配置 | 配置名称、阈值参数、生效范围 |
| 重训触发 | `retrain` | 重训触发 | 触发原因、触发时间、新增样本数 |
| 对比视图 | `comparison` | 对比视图 | 对比名称、版本A、版本B |
| 标签建议 | `tag` | 标签建议 | 案例编号、建议标签、关联案例 |
| 超时提醒 | `overdue` | 超时提醒 | 案例编号、超时时长、提醒次数 |

## 成对双模型对照（/api/pair）

批量处理外的成对任务入口：质检负责人多选案例发起整组对照，同一份案例正文
（建任务时快照并计算 `body_fingerprint`）分别送两个模型版本推理。

- 存储模块：`pair_task`（任务）、`pair_item`（已配对项）、`pair_call`（两侧实际调用）、
  `pair_receipt`（模型回执）、`pair_report`（分歧报告）。这些模块不挂通用资源路由，
  只能走 `/api/pair/*`，避免绕过对照规则做通用增改。
- 同案同正文：两侧调用与回执共用同一正文指纹；回执正文指纹不符即拒绝并写明原因。
- 回执两类：对照回执绑定具体 `call_id`；常规预测走 `routine-receipts` 独立入口，
  永远不能充当某次对照的返回，右侧仍标记缺失。
- 送达与采纳分离：回执先登记（有效/已拒绝），由 `write-results` 统一采纳写入；
  补算会把旧调用置「已作废」，迟到的旧回执拒绝留痕，同一侧只允许一项进入报告。
- 缺侧补算：仍缺一侧的项可从 `/api/pair/items/{id}` 案例详情继续补算，生成第 N 次调用。
- 发布报告：全部两侧已齐才可发布；报告逐条关联两边实际采纳的调用与回执，
  被拒候选只在 `rejected_receipts` 留痕，不计入结果。
- 回执无法关联/重复送达返回 400（不落库）；迟到、正文不符、常规预测返回 422（已落库留痕）。

后端测试（标准库，无需额外依赖）：

```bash
cd backend
.venv/bin/python -I tests/test_pair_flow.py   # 领域规则与关键时序
.venv/bin/python -I tests/test_pair_api.py    # 真实 uvicorn 进程的 HTTP 全链路
```

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
