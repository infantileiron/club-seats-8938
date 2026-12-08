# 晚汀独立影院·电影社候补席位

晚汀电影社把临时退回的座位按入队时间、社员近期偏好和片目去重交给下一位合适会员。

## 本地运行

运行环境为 Python 3.11.2。只使用标准库，SQLite 以 WAL 模式保存状态。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app deltas --limit 4
python3 -m app --actor demo-viewer --role viewer search examples/query.json
python3 -m app --actor demo-viewer --role viewer search examples/dirty-query.json
python3 -m app operate examples/operation.json --key sample-operation
python3 -m unittest
python3 benchmarks/query_replay.py
```

正常样例首条结果为 `WT-Q01`。异常样例结果为空或需澄清。

## 类型写法等价与候补顺序

片目资料和观看记录中的类型标签可能写成全角或半角、大小写也不统一（如 `Sci-Fi` / `SCI-FI` / `sci-fi` / `ＳＣＩ－ＦＩ`）。系统在排序匹配时对标签做 NFKC 归一与 `casefold`，资料员确认的等价写法产生相同的偏好分，候补顺序只由评分、入队时间和记录 id 决定：评分相同则较早入队者在前，再相同按 id 稳定排序。

`search` 返回的 `items` 就是每场的候补顺序，每项含从 1 开始的 `rank`，可经 CLI 或 `POST /v1/search` 回读。归一化不触碰存储：事件原文（含原始标签写法）保存在 `documents` 与发布快照 `release_documents` 中，可按原样查回。发布在单个 SQLite 事务内完成文档、索引与 `live` 指针切换；切换失败整体回滚，线上仍保留上一版 generation 的结果。

`benchmarks/query_replay.py` 以 5000 条记录、200 次查询回放校验延迟，要求 p95 ≤ 120 毫秒。

## 业务流程

- 15:00 场务录入三个放映厅仍可分配的座位、片目和开场分钟。
- 15:10 社员申报最多两人、无障碍要求与可到场时段。
- 15:20 系统优先使用较早候补记录，并按社员近期到场偏好平衡相近入队单。
- 15:25 同片已看过或已锁其他场次的社员跳过本次推荐。
- 16:00 场务留出一个限时席位，发给候补社员本人确认。
- 16:15 超时席位恢复，剧场交班单核验已认领人数与可分配余量。

## HTTP 服务

设置三个不同的 CATALOG_*_TOKEN 后运行 `python3 -m app serve --seed`。使用 Docker 时，也可运行 `docker compose up --build`。默认绑定同机的 8000 端口。

可用接口见 [HTTP 字段](docs/http.md)，上线与回滚规则见 [变更发布](docs/releases.md)。
