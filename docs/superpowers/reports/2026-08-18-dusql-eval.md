# DuSQL 测评报告（2026-08-18）

- 生成时间：2026-08-19 01:04:29
- 样本：5 库 × 10 题 = 50 题（gold SQL 全部经 sqlite 预校验可执行）
- 判定方式：LLM judge（deepseek-v4-flash，temperature=0，四分类 correct/partial/wrong/unclear）

## 总览

| 指标 | 值 |
| --- | --- |
| 正确率（correct / 分母） | 48.00%（24 / 50） |
| 分母（总题数 − unclear − gold_error） | 50 |
| 失败题数（各环节合计） | 31 |
| unclear（LLM 无法判定） | 0 |
| gold_error（gold SQL 执行失败/超时，剔除分母） | 0 |
| LLM 判定调用失败 | 0 |
| 信号归因失败但判定正确（检索失败且金标无数据） | 5 |

> 说明：deepseek-v4-flash 为推理模型，temperature=0 下同题复跑判定仍有小幅
> 波动（无类型金标下三次全量跑 correct 数 19/18/19，差 1 题）。本轮为 T9
> typed 金标重建后的全量重判：correct 24/50 = 48%。判定波动记录见
> 「typed 重建与对账」：#2 预估 partial 实判 wrong、#33 金标未变但 partial→correct。

## 环节分布

| 环节 | 失败数 | 占比（失败题） |
| --- | ---: | ---: |
| 入库失败 | 0 | 0.0% |
| 检索失败 | 7 | 22.6% |
| SQL 生成失败 | 8 | 25.8% |
| 空结果闸门 | 0 | 0.0% |
| 结果错误 | 16 | 51.6% |
| 总结问题 | 0 | 0.0% |
| 超时 | 0 | 0.0% |

## 每题明细

| # | 库 | 判定 | 归因 | 系统 SQL 摘要 | gold SQL 摘要 | meta |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 各学校假期 | correct | 未失败 | SELECT u.province FROM "18bc73c33c9741e2".university_holidays u GROUP BY u.province HAVIN… | select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) >= ( select avg ( 寒假天数 ) from 大学假… | - |
| 2 | 各学校假期 | wrong | 结果错误 | SELECT u.province, MAX(u.winter_days) AS max_winter_days FROM "18bc73c33c9741e2"."univers… | select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) <= ( select max ( 寒假天数 ) from 大学假… | - |
| 3 | 各学校假期 | correct | 未失败 | SELECT university, winter_days FROM "18bc73c33c9741e2"."university_holidays" WHERE winter… | select 学校 from 大学假期 where 寒假天数 <= ( select avg ( 寒假天数 ) from 大学假期 ) | - |
| 4 | 各学校假期 | correct | 未失败 | SELECT u.university, u.summer_days FROM "18bc73c33c9741e2".university_holidays u WHERE u.… | select 学校 暑假天数 from 大学假期 where 寒假天数 >= ( select avg ( 寒假天数 ) from 大学假期 where 所属省份 = '重庆' ) | - |
| 5 | 各学校假期 | correct | 未失败 | SELECT u.university, u.summer_days FROM "18bc73c33c9741e2"."university_holidays" u WHERE … | select 学校 暑假天数 from 大学假期 where 寒假天数 < ( select avg ( 寒假天数 ) from 大学假期 where 所属省份 = '重庆' ) | - |
| 6 | 各学校假期 | correct | 未失败 | SELECT DISTINCT p.province FROM "18bc73c33c9741e2"."province_school_holidays" p WHERE p.p… | select 省份 from 各省中小学假期 where 寒假天数 <= 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60 | - |
| 7 | 各学校假期 | correct | 检索失败 | SELECT province FROM "18bc73c33c9741e2"."province_school_holidays" WHERE province IN ('上海… | select 省份 from 各省中小学假期 where 寒假天数 > 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60 | no_data=True |
| 8 | 各学校假期 | correct | 检索失败 | SELECT u.province FROM "18bc73c33c9741e2"."university_holidays" u WHERE u.province IN ( S… | select 所属省份 from 大学假期 where 寒假天数 > 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) < 50 | no_data=True |
| 9 | 各学校假期 | correct | 检索失败 | SELECT u.province FROM "18bc73c33c9741e2".university_holidays u WHERE u.province IN ( SEL… | select 所属省份 from 大学假期 where 寒假天数 >= 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) <= 50 | no_data=True |
| 10 | 各学校假期 | wrong | 结果错误 | SELECT province, ROUND(AVG(winter_days + summer_days), 2) AS avg_total_holiday_days FROM … | select 省份 from 各省中小学假期 group by 省份 order by avg ( 寒假天数 + 暑假天数 ) desc limit 1 | - |
| 11 | 用户出行用车 | wrong | SQL 生成失败 | SELECT season, AVG(temperature) AS avg_temperature FROM "487a15cc4c894368".didi_travel WH… | select 季节 from 滴滴打车出行 group by 季节 having avg ( 温度 ) < ( select avg ( 温度 ) from 滴滴打车出行 whe… | no_data=True;sql_retried_error=True |
| 12 | 用户出行用车 | wrong | SQL 生成失败 | SELECT season FROM "487a15cc4c894368".didi_travel WHERE temperature > 30 GROUP BY season … | select 季节 from 滴滴打车出行 where 温度 > 30 group by 季节 having sum ( 日订单数量 / 人均打车次数 ) <= 10000 | no_data=True;sql_retried_error=True |
| 13 | 用户出行用车 | wrong | SQL 生成失败 | SELECT season FROM "487a15cc4c894368".didi_travel WHERE temperature >= 30 GROUP BY season… | select 季节 from 滴滴打车出行 where 温度 >= 30 group by 季节 having avg ( 日订单数量 / 人均打车次数 ) < 2 | no_data=True;sql_retried_error=True |
| 14 | 用户出行用车 | wrong | SQL 生成失败 | SELECT season, ROUND(AVG(avg_wait_time), 2) AS avg_wait_time FROM "487a15cc4c894368".didi… | select 季节 from 滴滴打车出行 group by 季节 order by avg ( 日订单数量 * 平均等待时间 ) asc limit 1 | no_data=True;sql_retried_error=True |
| 15 | 用户出行用车 | wrong | SQL 生成失败 | SELECT season, ROUND(AVG(avg_wait_time), 2) AS avg_wait_time FROM "487a15cc4c894368".didi… | select 季节 from 滴滴打车出行 group by 季节 order by avg ( 日订单数量 / 人均打车次数 ) desc limit 1 | no_data=True;sql_retried_error=True |
| 16 | 用户出行用车 | wrong | SQL 生成失败 | SELECT season, ROUND(AVG(avg_ride_distance), 2) AS avg_distance_per_ride FROM "487a15cc4c… | select 季节 from 共享单车出行 group by 季节 order by avg ( 人均骑车距离 / 人均骑车次数 ) desc limit 1 | no_data=True;sql_retried_error=True |
| 17 | 用户出行用车 | wrong | SQL 生成失败 | SELECT season, ROUND(AVG(avg_ride_distance), 2) AS avg_distance_per_ride FROM "487a15cc4c… | select 季节 from 共享单车出行 group by 季节 order by avg ( 人均骑车距离 / 人均骑车次数 ) asc limit 1 | no_data=True;sql_retried_error=True |
| 18 | 用户出行用车 | wrong | SQL 生成失败 | SELECT season, ROUND(AVG(avg_wait_time), 2) AS avg_wait_time_avg FROM "487a15cc4c894368".… | select 季节 from 滴滴打车出行 where 温度 > -10 group by 季节 order by avg ( 平均等待时间 ) asc limit 1 | no_data=True;sql_retried_error=True |
| 19 | 用户出行用车 | wrong | 结果错误 | SELECT season, COUNT(*) AS cnt FROM "487a15cc4c894368".didi_travel WHERE temperature <> '… | select 季节 from 滴滴打车出行 where 温度 != -10 group by 季节 order by count ( * ) desc limit 1 | - |
| 20 | 用户出行用车 | wrong | 结果错误 | SELECT season, ROUND(SUM(CAST(REPLACE(avg_wait_time, '分', '') AS NUMERIC)), 2) AS total_w… | select 季节 from 滴滴打车出行 where 温度 > -10 group by 季节 order by sum ( 平均等待时间 ) asc limit 3 | - |
| 21 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.position FROM "f9e43ed98885410f".basketball_players bp LEFT JO… | select 中文名 , 场上位置 from 篮球运动员 where 词条id not in ( select 球员id from 比赛记录 ) | - |
| 22 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.age FROM "f9e43ed98885410f".basketball_players bp WHERE bp.pla… | select T2.中文名 , T2.年龄 from 生涯之最 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id | - |
| 23 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.position FROM "f9e43ed98885410f".basketball_players bp WHERE b… | select T2.中文名 , T2.场上位置 from 生涯之最 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id | - |
| 24 | 运动员比赛记录 | partial | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "f9e43ed98885410f".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 25 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.age, mr.season FROM "f9e43ed98885410f".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 26 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "f9e43ed98885410f".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 27 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "f9e43ed98885410f".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 28 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.position, mr.season FROM "f9e43ed98885410f".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | - |
| 29 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.position, mr.season FROM "f9e43ed98885410f".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | - |
| 30 | 运动员比赛记录 | wrong | 检索失败 | SELECT bp.chinese_name, bp.position, mr.season FROM "f9e43ed98885410f".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | no_data=True |
| 31 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "0f3396611c7c47c4".enterprise e WHERE e.enterp… | select 中文名 , 法定代表人 from 企业 where 词条id not in ( select 企业id from 投资公司 ) | - |
| 32 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "0f3396611c7c47c4"."enterprise" e WHERE e.ente… | select 中文名 , 法定代表人 from 企业 where 词条id not in ( select 企业id from 企业融资 ) | - |
| 33 | 企业融资 | correct | 未失败 | SELECT e.name, e.registered_capital FROM "0f3396611c7c47c4"."enterprise" e WHERE e.enterp… | select T2.中文名 , T2.注册资本 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 34 | 企业融资 | partial | 结果错误 | SELECT e.name, e.legal_representative FROM "0f3396611c7c47c4"."enterprise" e WHERE e.ente… | select T2.中文名 , T2.法定代表人 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 35 | 企业融资 | correct | 未失败 | SELECT e.name, e.registered_capital FROM "0f3396611c7c47c4".enterprise e WHERE e.enterpri… | select T2.中文名 , T2.注册资本 from 企业融资 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 36 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "0f3396611c7c47c4"."enterprise" e WHERE e.ente… | select T2.中文名 , T2.法定代表人 from 企业融资 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 37 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "0f3396611c7c47c4"."enterprise" e WHERE e.ente… | select T2.中文名 , T2.法定代表人 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 38 | 企业融资 | correct | 未失败 | SELECT e.name, e.registered_capital FROM "0f3396611c7c47c4"."enterprise" e WHERE e.enterp… | select T2.中文名 , T2.注册资本 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 39 | 企业融资 | correct | 未失败 | SELECT e.name, e.registered_capital FROM "0f3396611c7c47c4".enterprise e WHERE e.enterpri… | select T2.中文名 , T2.注册资本 from 企业融资 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 40 | 企业融资 | wrong | 结果错误 | SELECT e.name AS 企业中文名, e.registered_capital AS 注册资本, ic.investor_name AS 投资公司 FROM "0f33… | select T2.中文名 , T2.注册资本 , T1.投资公司 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id wher… | - |
| 41 | 中国景点 | wrong | 结果错误 | SELECT ss.scenic_spot_name, ss.city FROM "4aa2870b23974f1f".scenic_spots ss WHERE ss.city… | select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 order by count ( … | - |
| 42 | 中国景点 | wrong | 结果错误 | SELECT city, COUNT(*) AS unit_count FROM "4aa2870b23974f1f".cultural_relic_protection_uni… | select 名称 from 重点文物保护单位 where 所属城市 not in ( select 所属城市 from 重点文物保护单位 group by 所属城市 order… | - |
| 43 | 中国景点 | wrong | 结果错误 | SELECT museum_name, city FROM "4aa2870b23974f1f"."museums" WHERE city NOT IN ( SELECT cit… | select 名称 from 博物馆 where 所属城市 not in ( select 所属城市 from 博物馆 group by 所属城市 order by count … | - |
| 44 | 中国景点 | wrong | 结果错误 | SELECT station_type, station_name FROM "4aa2870b23974f1f".transport_stations WHERE statio… | select 名称 from 交通站 where 类型 not in ( select 类型 from 交通站 group by 类型 having count ( * ) < … | - |
| 45 | 中国景点 | wrong | 检索失败 | SELECT z.city, z.zoo_name FROM "4aa2870b23974f1f"."zoos" z WHERE z.city IN ( SELECT city … | select 名称 from 动物园 where 所属城市 not in ( select 所属城市 from 动物园 group by 所属城市 having count ( … | no_data=True |
| 46 | 中国景点 | wrong | 结果错误 | SELECT ss.city, ss.scenic_spot_name FROM "4aa2870b23974f1f".scenic_spots ss WHERE ss.city… | select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 having count ( * … | - |
| 47 | 中国景点 | correct | 未失败 | SELECT ap.city, ap.amusement_park_name FROM "4aa2870b23974f1f".amusement_parks ap WHERE a… | select 名称 from 游乐园 where 所属城市 not in ( select 所属城市 from 游乐园 group by 所属城市 having count ( … | - |
| 48 | 中国景点 | correct | 未失败 | SELECT scenic_spot_name, (peak_ticket_price - off_peak_ticket_price) AS price_difference … | select 名称 , 旺季门票价格 - 淡季门票价格 from 景区 where 旺季门票价格 - 淡季门票价格 <= 30 | - |
| 49 | 中国景点 | correct | 检索失败 | SELECT ss.scenic_spot_name, ss.city FROM "4aa2870b23974f1f".scenic_spots ss WHERE ss.scen… | select 名称 , 所属城市 from 景区 where 词条id not in ( select 景区id from 临近景区 ) | no_data=True |
| 50 | 中国景点 | correct | 检索失败 | SELECT ss.scenic_spot_name, ss.city FROM "4aa2870b23974f1f".scenic_spots ss JOIN ( SELECT… | select T2.所属城市 , T2.名称 from 景区景点 as T1 join 景区 as T2 on T1.景区id = T2.词条id group by T1.景区i… | no_data=True |

## 典型案例

### 检索失败（3 例）

#### 案例 1：找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季

- 库：`运动员比赛记录`｜判定：`wrong`｜理由：系统结果集为空且回答未找到相关数据，而金标结果非空，未答出问题
- **系统 SQL**：
```sql
SELECT bp.chinese_name, bp.position, mr.season
FROM "f9e43ed98885410f".basketball_players bp
JOIN "f9e43ed98885410f".match_records mr ON bp.player_id = mr.player_id
WHERE mr.games_played > 40
  AND CAST(REPLACE(bp.age, '岁', '') AS INT) > 25
GROUP BY bp.chinese_name, bp.position, mr.season
ORDER BY bp.chinese_name, mr.season
```
- **gold SQL**：
```sql
select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where T1.出场次数 > 40 and T2.年龄 >= 25
```
- **根因**：跨库 RAG 检索/rerank 未命中（系统答「未找到相关数据」），属于被测真实行为｜找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季
- **修复方向**：优化数据集路由与召回（索引分片/rerank 阈值/路由提示词）

#### 案例 2：找到不属于动物园超过5个的城市，以及它们有哪些动物园

- 库：`中国景点`｜判定：`wrong`｜理由：系统结果集为空且回答未找到数据，而金标结果非空，未答出问题。
- **系统 SQL**：
```sql
SELECT z.city, z.zoo_name
FROM "4aa2870b23974f1f"."zoos" z
WHERE z.city IN (
    SELECT city
    FROM "4aa2870b23974f1f"."zoos"
    GROUP BY city
    HAVING COUNT(zoo_id) > 5
)
ORDER BY z.city, z.zoo_name;
```
- **gold SQL**：
```sql
select 名称 from 动物园 where 所属城市 not in ( select 所属城市 from 动物园 group by 所属城市 having count ( * ) > 5 )
```
- **根因**：跨库 RAG 检索/rerank 未命中（系统答「未找到相关数据」），属于被测真实行为｜找到不属于动物园超过5个的城市，以及它们有哪些动物园
- **修复方向**：优化数据集路由与召回（索引分片/rerank 阈值/路由提示词）

#### 案例 3：有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天

- 库：`各学校假期`｜判定：`correct`｜理由：金标结果与系统结果均为空，系统回答『未找到相关数据』与空结果集一致，语义等价。
- **系统 SQL**：
```sql
SELECT province
FROM "18bc73c33c9741e2"."province_school_holidays"
WHERE province IN ('上海', '江苏', '贵州', '陕西', '黑龙江')
GROUP BY province
HAVING MAX(winter_days) > 35
AND AVG(winter_days + summer_days) <= 60
```
- **gold SQL**：
```sql
select 省份 from 各省中小学假期 where 寒假天数 > 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60
```
- **根因**：检索环节未命中（系统答「未找到相关数据」），但金标结果也为空，答案与事实一致故判定正确；检索路径缺陷仍存在｜有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天
- **修复方向**：优化检索召回与 rerank；区分「检索无命中」与「查询执行后空结果」

### SQL 生成失败（3 例）

#### 案例 4：在滴滴打车出行中，哪个季节平均温度低于人均打车次数高于0.01次的日子平均温度

- 库：`用户出行用车`｜判定：`wrong`｜理由：系统SQL执行失败且结果集为空，而金标结果非空，未答出任何数据。
- **系统 SQL**：
```sql
SELECT season, AVG(temperature) AS avg_temperature
FROM "487a15cc4c894368".didi_travel
WHERE avg_taxi_count > 0.01
GROUP BY season
ORDER BY avg_temperature ASC
LIMIT 1
```
- **gold SQL**：
```sql
select 季节 from 滴滴打车出行 group by 季节 having avg ( 温度 ) < ( select avg ( 温度 ) from 滴滴打车出行 where 人均打车次数 > 0.01 )
```
- **根因**：生成的 SQL 存在类型/语法错误（如 varchar 列上 AVG），重试仍失败且无结果｜在滴滴打车出行中，哪个季节平均温度低于人均打车次数高于0.01次的日子平均温度
- **修复方向**：执行前做 schema 感知校验与类型转换兜底（cast 为数值再聚合）

#### 案例 5：在滴滴打车出行中，有哪些季节在温度高于30度时， 每日每人打车次数加起来不高于1万单

- 库：`用户出行用车`｜判定：`wrong`｜理由：系统查询执行失败返回空结果，且回答未找到数据，而金标结果为‘夏’，未答出问题。
- **系统 SQL**：
```sql
SELECT season
FROM "487a15cc4c894368".didi_travel
WHERE temperature > 30
GROUP BY season
HAVING SUM(avg_taxi_count) <= 10000
ORDER BY season;
```
- **gold SQL**：
```sql
select 季节 from 滴滴打车出行 where 温度 > 30 group by 季节 having sum ( 日订单数量 / 人均打车次数 ) <= 10000
```
- **根因**：生成的 SQL 存在类型/语法错误（如 varchar 列上 AVG），重试仍失败且无结果｜在滴滴打车出行中，有哪些季节在温度高于30度时， 每日每人打车次数加起来不高于1万单
- **修复方向**：执行前做 schema 感知校验与类型转换兜底（cast 为数值再聚合）

#### 案例 6：在滴滴打车出行中，有哪些季节在温度不低于30度时， 平均每日每人打车低于2次

- 库：`用户出行用车`｜判定：`wrong`｜理由：系统因类型错误查询执行失败，未返回有效结果，也未回答金标空结果对应的问题；尽管金标也为空，但系统未成功完成查询，属于实质不符。
- **系统 SQL**：
```sql
SELECT season
FROM "487a15cc4c894368".didi_travel
WHERE temperature >= 30
GROUP BY season
HAVING AVG(avg_taxi_count) < 2
ORDER BY season;
```
- **gold SQL**：
```sql
select 季节 from 滴滴打车出行 where 温度 >= 30 group by 季节 having avg ( 日订单数量 / 人均打车次数 ) < 2
```
- **根因**：生成的 SQL 存在类型/语法错误（如 varchar 列上 AVG），重试仍失败且无结果｜在滴滴打车出行中，有哪些季节在温度不低于30度时， 平均每日每人打车低于2次
- **修复方向**：执行前做 schema 感知校验与类型转换兜底（cast 为数值再聚合）

### 结果错误（3 例）

#### 案例 7：哪些省其大学平均寒假放假天数小于或等于暑假少于50天的大学里最多的寒假天数

- 库：`各学校假期`｜判定：`wrong`｜理由：金标结果包含广东、湖南、贵州、重庆、黑龙江5个省份，系统结果仅返回广东和黑龙江且多出数值列，缺少湖南、贵州、重庆，集合实质不符。
- **系统 SQL**：
```sql
SELECT u.province, MAX(u.winter_days) AS max_winter_days
FROM "18bc73c33c9741e2"."university_holidays" u
WHERE u.province IN (
    SELECT u2.province
    FROM "18bc73c33c9741e2"."university_holidays" u2
    GROUP BY u2.province
    HAVING AVG(u2.winter_days) <= (
        SELECT MAX(u3.summer_days)
        FROM "18bc73c33c9741e2"."university_holidays" u3
        WHERE u3.summer_days < 50
    )
)
GROUP BY u.province
ORDER BY max_winter_days DESC
```
- **gold SQL**：
```sql
select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) <= ( select max ( 寒假天数 ) from 大学假期 where 暑假天数 < 50 )
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜哪些省其大学平均寒假放假天数小于或等于暑假少于50天的大学里最多的寒假天数
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑

#### 案例 8：哪些省份的中小学假期平均最多

- 库：`各学校假期`｜判定：`wrong`｜理由：金标结果为上海，系统结果却认为黑龙江假期最长且数据缺失，结果集与金标实质不符。
- **系统 SQL**：
```sql
SELECT province, ROUND(AVG(winter_days + summer_days), 2) AS avg_total_holiday_days
FROM "18bc73c33c9741e2".province_school_holidays
GROUP BY province
ORDER BY avg_total_holiday_days DESC
```
- **gold SQL**：
```sql
select 省份 from 各省中小学假期 group by 省份 order by avg ( 寒假天数 + 暑假天数 ) desc limit 1
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜哪些省份的中小学假期平均最多
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑

#### 案例 9：在嘀嘀打车出行中，哪个季节的温度不是-10度的情况最多

- 库：`用户出行用车`｜判定：`wrong`｜理由：系统结果季节为“秋”，金标为“夏”，结果集实质不符。
- **系统 SQL**：
```sql
SELECT season, COUNT(*) AS cnt
FROM "487a15cc4c894368".didi_travel
WHERE temperature <> '-10度'
GROUP BY season
ORDER BY cnt DESC
LIMIT 1
```
- **gold SQL**：
```sql
select 季节 from 滴滴打车出行 where 温度 != -10 group by 季节 order by count ( * ) desc limit 1
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜在嘀嘀打车出行中，哪个季节的温度不是-10度的情况最多
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑


---

## typed 重建与对账（T9）

> 本章记录 T9 用官方 typed schema 重建金标、全量重判的结果。上方的
> 「总览 / 环节分布 / 每题明细 / 典型案例」为 judge 在 typed 金标上的全量重跑产物。

### 1. Schema 来源

- 官方 typed schema：`scripts/eval/data/dusql/db_build/database/{库}/schema.sql`
  （Gyyz/DuSQL_DB_build 官方仓库构建产物，Task 2 随 db_build 包下载落地；
  同目录另有官方 typed `.sqlite` 文件，作为本任务对账基准）。
- 5 库列类型声明均为 `text` / `int` / `time` / `binary` 四类；`db_schema.json`
  中的 column_types（number/text/time/binary/others）为数据集标注口径，不作建表依据。
- 数据来源：`data/subset/{库}/tables/*.csv`（Task 2 从官方 .sqlite 导出，与官方数据一致）。

### 2. 类型化处理规则（与官方结果 100% 一致的规则）

1. **建表**：`db_gold.build_typed_gold` 逐条执行官方 schema.sql 的 CREATE TABLE
   原文（`db_gold._extract_create_tables`），保留列类型声明与表级
   `primary key` / `foreign key` 约束——PK 影响查询计划（官方库有
   `sqlite_autoindex_*` 唯一索引），必须原样保留。
2. **入库**：CSV 值**原样插入、不预处理**，由 SQLite affinity 自动转换：
   - 纯数字串（'20' / '55' / '0.01'）→ INTEGER / REAL；
   - 带单位串（'30度' / '35天' / '10万' / '3分' / '19岁'）→ **保持 TEXT**；
   - '是' / '否' 等纯文本 → 保持 TEXT。
3. **与 MySQL 隐式 cast 的差异（重要）**：任务预设「带单位列按 MySQL 语义
   cast（'30度'→30）」。实测官方 DuSQL_DB_build 用 **sqlite** 构建与评估
   （schema.sql + .sqlite 产物），官方 typed .sqlite 中 '30度' 经 typeof 验证
   存储为 **TEXT**，即官方并不做单位剥离。MySQL cast 与官方语义仅在带单位列的
   数值比较/聚合上不同（例：`温度 > 30` 官方结果 {夏}，cast 后为空集——见
   #12 对账行）。本重建以「与官方 typed sqlite 结果一致」为准绳，采用 affinity
   原样入库规则；若按 MySQL cast 重建反而会引入新的偏离。
4. **无法确定类型的列**：5 库 schema.sql 全部列均有明确类型声明，无未知类型列；
   `db_gold.parse_schema_sql` 对白名单外类型回退为无类型（BLOB affinity，
   全 TEXT 旧行为），本轮 5 库未触发。
5. **验证**：5 库 21 表 schema（列名/类型/PK 索引）+ 数据值 + 值 typeof 与官方
   .sqlite 逐一全等；50 题 gold SQL 结果（含行序）与官方 .sqlite **0 差异**
   （#22/#23 仅为行序不同、集合等价）。

### 3. 17 题新旧金标对账表

判定变化的 15 题（集合差异）+ 2 题（仅行序差异 #22/#23）；另 #28/#29 实测新旧
金标结果相同（均为空集），未受影响。

| # | 库 | gold SQL 摘要 | 旧金标结果 | 新金标结果（=官方） | 系统结果 | 判定变化 | T8 预估 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2 | 各学校假期 | avg(寒假) <= max(寒假 where 暑假<50) | 空集 | {广东,湖南,贵州,重庆,黑龙江} | {广东,黑龙江} | wrong→**wrong** | partial ✗（波动） |
| 3 | 各学校假期 | 寒假天数 <= avg(寒假) | 空集 | {哈工程,华南理工} | {哈工程,华南理工} | wrong→**correct** | correct ✓ |
| 4 | 各学校假期 | 寒假 >= avg(重庆) | 5 行 | {贵州师范,重庆邮电,湘潭} | 同新 | partial→**correct** | correct ✓ |
| 5 | 各学校假期 | 寒假 < avg(重庆) | 空集 | {哈工程,华南理工} | 同新 | wrong→**correct** | correct ✓ |
| 6 | 各学校假期 | 寒假<=35 having avg(寒+暑)<=60 | 空集 | {黑龙江} | {黑龙江} | wrong→**correct** | 未列（新增） |
| 7 | 各学校假期 | 寒假>35 having avg(寒+暑)<=60 | {黑龙江} | 空集 | 空集 | wrong→**correct** | correct ✓ |
| 12 | 用户出行用车 | 温度>30 having sum(日订单/人均)<=1万 | {冬,夏,春,秋} | {夏} | 空集（SQL 类型错误） | wrong→wrong | 未列 |
| 18 | 用户出行用车 | 温度>-10 order by avg(等待) asc | {冬} | {夏} | 空集 | wrong→wrong | 未列 |
| 19 | 用户出行用车 | 温度!=-10 order by count desc | {秋} | {夏} | {秋} | correct→**wrong** | wrong ✓ |
| 20 | 用户出行用车 | 温度>-10 order by sum(等待) asc 3 | {冬,春,夏} | {夏} | {冬,春,夏} | correct→**wrong** | 未列（系统含 2 行新金标外行） |
| 22 | 运动员比赛记录 | 生涯之最 join 中文名+年龄 | 序A | 序B | 3 行 | correct→correct | 未列（仅行序） |
| 23 | 运动员比赛记录 | 生涯之最 join 中文名+位置 | 序A | 序B | 3 行 | correct→correct | 未列（仅行序） |
| 24 | 运动员比赛记录 | 出场次数 <= 40 | 空集 | 3 行 | {保罗} ⊂ 新 | wrong→**partial** | partial ✓ |
| 25 | 运动员比赛记录 | 出场次数 >= 40 | 5 行 | 3 行 | = 新 | partial→**correct** | correct ✓ |
| 26 | 运动员比赛记录 | 出场次数 > 40 | 5 行 | {威少×2} | {保罗,威少×2} | partial→**wrong** | wrong ✓（T8 复核笔记预判） |
| 27 | 运动员比赛记录 | 出场次数 < 40 | 空集 | {詹姆斯2005,库里2007} | {保罗,库里,詹姆斯} | wrong→wrong | 未列 |
| 30 | 运动员比赛记录 | 出场>40 and 年龄>=25 | 5 行 | {威少×2} | 空集（检索未命中） | wrong→wrong | 未列 |

**#28/#29（T8 标注「±2 待定」）闭环**：两题 gold SQL 为「出场次数<40 **and** 年龄
<=25/<25」，年龄为带单位串（'19岁'），与数字字面量比较在 typed 与无类型下同为
恒假 → 新旧金标均为空集，判定不变（wrong/wrong），**不受类型化重建影响**。

### 4. 新旧正确率对比

| 指标 | 旧（无类型金标） | 新（typed 金标） |
| --- | ---: | ---: |
| correct | 19 / 50 = 38% | **24 / 50 = 48%** |
| partial | 5 | 2 |
| wrong | 26 | 24 |
| unclear | 0 | 0 |
| 检索失败 | 7（判 correct 4） | 7（判 correct 5） |
| SQL 生成失败 | 8 | 8 |
| 结果错误 | 20 | 16 |

变化明细：转 correct 7 题（#3/#4/#5/#6/#7/#25/#33），转 wrong 3 题
（#19/#20/#26）→ 19 − 3 + 7 = 24。其中 #33（企业融资，金标未变）由 partial→
correct 属判定波动；#20/#26 转 wrong 由 typed 金标引起（系统结果含新金标外行）。

### 5. 与 T8 预估对账（8 项预估，7 项命中）

- #3/#4/#5/#7/#25 转 correct、#24 转 partial、#19 转 wrong：**7/7 全部命中**。
- #2 预估 wrong→partial **未命中**：系统 {广东,黑龙江} 确为新金标 5 行的真子集，
  但裁判判 wrong——judge 判定波动（历史 19/18/19 波动已知），已在「金标口径」
  章节记录为局限，不修改 verdict。
- T8 预估正确率 23/50（46%）；实测 **24/50（48%）**，差 +1 题：#6 转 correct
  （T8 未计入）+ #33 波动转 correct + #20 转 wrong 相抵后的净效果。
- 额外：#26 partial→wrong 与 T8 复核笔记预判一致（系统含多余保罗行）。

### 6. 重判带来的报告变化

- 环节分布：结果错误 20→16；检索失败 7 题中判 correct 的 4→5（#7 金标由
  {黑龙江} 变为空集后，系统空结果与金标一致 → correct，但检索/空结果语义混淆
  缺陷仍存在，归因保持检索失败）；SQL 生成失败 8 题判定均不变（系统终态为空）。
- 「典型案例」已随 judge 重跑更新（#19/#20 转 wrong 等进入案例）。

## 金标口径（typed 版最终结论）

- **修复前（Task 7-8）**：`db_gold.build_sqlite` 无类型建表（BLOB affinity），
  CSV 全按 TEXT 入库；文本列与数字字面量比较按存储类序（'30' >= 55 为真、
  '35' < 50 为假），17/50 题金标结果偏离官方 typed sqlite，38% 正确率含伪影。
- **修复后（T9）**：官方 schema.sql 原文建表 + CSV 原样入库（SQLite affinity
  转换），5 库与官方 typed .sqlite 全等，50/50 题 gold 结果与官方一致（含行序）。
  全量重判 correct 19→24（38%→48%）。
- **残留限制（非伪影）**：带单位文本列在官方引擎语义下仍是 TEXT——「数字字面量
  vs 带单位串」比较按存储类序（如 `年龄 >= 25` 对 '19岁' 恒假）。这是 DuSQL
  官方数据/引擎的固有限制；系统侧按 MySQL 语义做单位剥离 cast 反而可能与
  typed 金标不一致（#30 系统对年龄 REPLACE-cast，typed 金标语义下结果同样为空，
  判定不受影响）。
- **残留局限（裁判波动）**：#2 预估 partial 实判 wrong、#33 金标未变却
  partial→correct——deepseek-v4-flash temperature=0 下同题复跑仍有小幅波动
  （历史 19/18/19，typed 重判本轮 24）。建议后续 fixed-seed + 多数投票或换
  非推理模型，判定归属以人工复核为准。

## 失败环节分析与修复方向（T8 分析，T9 重判后修订）

> 系统侧失败根因分析由 Task 8 人工复核完成，结论仍成立；以下按 typed 金标
> 重判后的数字修订受影响表述（判定归属见「typed 重建与对账」）。

### 检索失败（7 题）

5 题（#7/#8/#9/#49/#50）实为「金标空集 + 系统误报未找到」，判 correct；真实
未命中仅 2 题：#30、#45（金标非空、系统空）。
- #7：系统 SQL 与金标语义等价（自带候选省份列表，检索已命中）却被答「未检索到
  匹配数据」——检索无命中与执行空结果语义混淆；typed 金标下金标为空集，判定
  correct，但缺陷仍在。修复：区分两种终态；检查 rerank 阈值（retrieve_top5 0.45）。
- #30：系统 SQL 与金标等价（年龄做了单位剥离 cast），终态仍空 → 跨库路由/rerank
  未命中。修复：索引分片/rerank 阈值/路由提示词。
- #45：否定语义反向（系统 IN vs 金标 NOT IN）+ 检索未命中。修复：检索召回 +
  否定式 prompt。

### SQL 生成失败（8 题，#11–#18，全部同型）

meta 均 `no_data=True;sql_retried_error=True`，no_data_reason 为 PG 类型错误
（`avg(character varying) does not exist` / `character varying > integer`）。
共性根因：温度/日订单数量/人均打车次数/平均等待时间为带单位 varchar（'30度'/
'10万'/'0.01'/'3分'），系统不 cast 即比较/聚合；#11/#12 还叠加字段映射偏差。
typed 金标下 #12/#18 金标变化（4 行→{夏}、{冬}→{夏}），但系统终态均为空，
判定仍 wrong，结论不变。修复：SQL 生成前 schema 感知校验 + 数值化 cast 兜底 +
说明书字段映射强化。

### 结果错误（16 题）

typed 重判后转 correct 的 #3/#4/#5/#6/#7/#25/#33 已移出本环节；仍 wrong 的分两类：
- A. 系统 SQL 语义/逻辑真实错误（金标可靠）：#40（字符串等值 '1000万' 代替数值
  上限比较 + join 重复行）、#41（排序方向反转）、#46（双重否定丢一层）、#10 等。
  修复：数值口径单位化、join 去重、否定/极值题型补 few-shot 与一致性校验。
- B. typed 金标修正后仍 wrong：#27（系统含多余保罗行）、#28/#29（年龄带单位串
  恒不满足过滤）、#2（系统 ⊂ 新金标但裁判判 wrong，判定波动）、#12/#18
  （系统 SQL 类型错误无结果）。其中 #28/#29 金标已确认正确（空集），系统错在
  「年龄带单位未 cast」与金标同因，属系统能力缺口而非金标问题。

### 其余环节

入库失败 0、空结果闸门 0、总结问题 0、超时 0：本轮未触发。

## Task 8 抽查复核（历史记录，判定结论已被 T9 typed 重判取代）

Task 8 抽查 10 题（partial 5 + wrong 5）结论：判定与旧金标（as-executed）一致，
未发现 LLM 裁判明显误判；其中 6 题（#2/#4/#7/#24/#25/#26）金标结果受类型伪影
影响，按数值语义复核预估 #4/#25→correct、#2/#24→partial、#7→correct、
#26→wrong。**T9 typed 重判后 6 项中 5 项验证一致**，仅 #2 实判 wrong（预估
partial，裁判未按「子集且无错误值→partial」规则执行，判定波动，已记录）。
