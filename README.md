# 围棋 AI 辅导 Demo

一个先跑通前后端链路的小 demo：

- 前端：React + Vite + Tailwind CSS + React Router
- 后端：Flask API + SQLite
- 当前 AI：固定文案 mock，保留 LangChain 接入位置

## 启动

后端：

```bash
cd backend
python3 app.py
```

前端：

```bash
cd frontend
/opt/homebrew/bin/npm install
/opt/homebrew/bin/npm run dev
```

打开 Vite 输出的地址，默认是 `http://127.0.0.1:5173/`。

后端数据会写入：

```bash
backend/data/go_tutor.sqlite
```

## 后端分层

后端按 DDD 风格拆成几层：

- `backend/app.py`：启动入口，只创建 Flask app。
- `backend/go_tutor/domain/`：领域层，包含围棋坐标、棋盘、提子、自杀禁入、简单劫、超级劫、终局计分和形势估算等纯规则。
- `backend/go_tutor/application/`：应用层，编排创建棋局、落子、停一手、认输、撤销、清空和形势判断等用例。
- `backend/go_tutor/infrastructure/`：基础设施层，包含 SQLite 仓储、表迁移、字段注释、旧 JSON 导入和 mock AI/LangChain 适配点。
- `backend/go_tutor/interfaces/`：接口层，包含 Flask 路由、请求校验、CORS 和错误响应转换。

## API

- `POST /api/games` 创建棋局，可传 `time_control` 配置时间规则，例如 `{"system":"absolute","main_time_ms":30000}` 或 `{"system":"byoyomi","main_time_ms":30000,"byoyomi_period_ms":10000,"byoyomi_periods":3}`
- `GET /api/games/<game_id>` 获取棋局
- `GET /api/games/<game_id>/position` 获取当前形势判断、空点归属和当前规则集计分估算
- `POST /api/games/<game_id>/moves` 落子并生成 mock AI 点评；可传 `time_spent_ms`，由后端扣时并在超时时写入 `result=B+T/W+T`
  - 普通落子会校验占点、提子、自杀禁入，并按 `ko_rule` 校验简单劫、位置超级劫或局面超级劫；超级劫命中时返回 `superko_not_allowed`
- `POST /api/games/<game_id>/pass` 停一手；可传 `time_spent_ms`；双方连续停一手后调用 AI/mock 自动标记候选死子，并进入确认阶段
- `POST /api/games/<game_id>/dead-stones` 保存死子标记，body 为 `{"stones":[{"x":0,"y":0}]}`；当前前端不开放人工标记，保留给后续复核/管理能力
- `POST /api/games/<game_id>/confirm-score` 记录一方死子确认，body 可传 `{"color":"black"}` 或 `{"color":"white"}`；黑白双方都确认后，按当前 `rule_set` 计分并结束棋局
- `POST /api/games/<game_id>/scoring-dispute` 对死子确认有异议，记录异议并恢复对局
- `POST /api/games/<game_id>/resign` 认输并结束棋局
- `POST /api/games/<game_id>/undo` 悔棋
- `DELETE /api/games/<game_id>/moves` 清空棋局
- `GET /api/schema/comments` 查看 SQLite 表和字段说明

## SQLite 表

SQLite 不支持 MySQL 的 `COMMENT '...'` 字段语法。本 demo 使用
`schema_comments` 表保存表和字段注释：

```bash
sqlite3 backend/data/go_tutor.sqlite \
  "select table_name, column_name, comment from schema_comments order by table_name, column_name;"
```

终局计分结果写在 `games` 表：

- `rule_set`：规则集，当前支持 `chinese`、`japanese`、`korean`、`aga`、`ing`
- `ko_rule`：劫规则变体，当前支持 `simple_ko`、`positional_superko`、`situational_superko`
- `time_control`：时间规则配置，当前支持 `none`、`absolute` 和 `byoyomi`
- `time_state`：双方当前棋钟状态，保存剩余主时间、读秒次数、累计耗时和是否超时
- `end_reason`：终局原因，当前支持 `two_passes`、`resign` 和 `timeout`
- `scoring_status`：终局计分状态，`confirming` 表示正在确认死子，`confirmed` 表示已完成计分
- `dead_stones`：AI/mock 自动标记并等待确认的死子 JSON 列表，保存 `x/y/coord/color/source/reason/confidence` 以支持完整复盘
- `scoring_confirmations`：死子确认记录，黑棋和白棋各确认一次后才正式计分
- `scoring_disputes`：死子确认异议记录，保存异议时间、当时的候选死子、原因和恢复后手番
- `scoring_started_at`：进入死子确认阶段的时间
- `black_score` / `white_score`：按当前规则集计分后的总分，白方已包含贴目
- `scoring_details`：JSON 计分明细，包含子数、空、单官、贴目、死子、胜者和胜差

## SGF 测试文件

规则集和劫规则变体的导入测试文件在：

```bash
backend/data/sgf_tests/
```

其中 `ruleset_*.sgf` 用于测试规则集配置，`ko_*.sgf` 用于测试劫规则配置。

## 定式 SGF 学习库

定式学习文件在：

```bash
backend/data/joseki/
```

当前按相关性分为小目、星位、三三、高目/目外等目录。每个 SGF 带中文注释和 variation 分支，可通过前端“导入SGF”后用 `<` / `>` 复盘主变化；子变化会保留在 SGF 语法树中，导出时不会丢失。

## 测试

后端规则回归：

```bash
cd backend
python3 -m pytest tests
```
