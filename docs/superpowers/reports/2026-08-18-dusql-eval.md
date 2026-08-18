# DuSQL 测评报告（2026-08-18）

- 生成时间：2026-08-19 00:37:57
- 样本：5 库 × 10 题 = 50 题（gold SQL 全部经 sqlite 预校验可执行）
- 判定方式：LLM judge（deepseek-v4-flash，temperature=0，四分类 correct/partial/wrong/unclear）

## 总览

| 指标 | 值 |
| --- | --- |
| 正确率（correct / 分母） | 38.00%（19 / 50） |
| 分母（总题数 − unclear − gold_error） | 50 |
| 失败题数（各环节合计） | 35 |
| unclear（LLM 无法判定） | 0 |
| gold_error（gold SQL 执行失败/超时，剔除分母） | 0 |
| LLM 判定调用失败 | 0 |
| 信号归因失败但判定正确（检索失败且金标无数据） | 4 |

> 说明：deepseek-v4-flash 为推理模型，temperature=0 下同题复跑判定仍有小幅波动（三次全量跑 correct 数 19/18/19，差 1 题），本报告取最后一次全量结果。

## 环节分布

| 环节 | 失败数 | 占比（失败题） |
| --- | ---: | ---: |
| 入库失败 | 0 | 0.0% |
| 检索失败 | 7 | 20.0% |
| SQL 生成失败 | 8 | 22.9% |
| 空结果闸门 | 0 | 0.0% |
| 结果错误 | 20 | 57.1% |
| 总结问题 | 0 | 0.0% |
| 超时 | 0 | 0.0% |

## 每题明细

| # | 库 | 判定 | 归因 | 系统 SQL 摘要 | gold SQL 摘要 | meta |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 各学校假期 | correct | 未失败 | SELECT u.province FROM "18bc73c33c9741e2".university_holidays u GROUP BY u.province HAVIN… | select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) >= ( select avg ( 寒假天数 ) from 大学假… | - |
| 2 | 各学校假期 | wrong | 结果错误 | SELECT u.province, MAX(u.winter_days) AS max_winter_days FROM "18bc73c33c9741e2"."univers… | select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) <= ( select max ( 寒假天数 ) from 大学假… | - |
| 3 | 各学校假期 | wrong | 结果错误 | SELECT university, winter_days FROM "18bc73c33c9741e2"."university_holidays" WHERE winter… | select 学校 from 大学假期 where 寒假天数 <= ( select avg ( 寒假天数 ) from 大学假期 ) | - |
| 4 | 各学校假期 | partial | 结果错误 | SELECT u.university, u.summer_days FROM "18bc73c33c9741e2".university_holidays u WHERE u.… | select 学校 暑假天数 from 大学假期 where 寒假天数 >= ( select avg ( 寒假天数 ) from 大学假期 where 所属省份 = '重庆' ) | - |
| 5 | 各学校假期 | wrong | 结果错误 | SELECT u.university, u.summer_days FROM "18bc73c33c9741e2"."university_holidays" u WHERE … | select 学校 暑假天数 from 大学假期 where 寒假天数 < ( select avg ( 寒假天数 ) from 大学假期 where 所属省份 = '重庆' ) | - |
| 6 | 各学校假期 | wrong | 结果错误 | SELECT DISTINCT p.province FROM "18bc73c33c9741e2"."province_school_holidays" p WHERE p.p… | select 省份 from 各省中小学假期 where 寒假天数 <= 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60 | - |
| 7 | 各学校假期 | wrong | 检索失败 | SELECT province FROM "18bc73c33c9741e2"."province_school_holidays" WHERE province IN ('上海… | select 省份 from 各省中小学假期 where 寒假天数 > 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60 | no_data=True |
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
| 19 | 用户出行用车 | correct | 未失败 | SELECT season, COUNT(*) AS cnt FROM "487a15cc4c894368".didi_travel WHERE temperature <> '… | select 季节 from 滴滴打车出行 where 温度 != -10 group by 季节 order by count ( * ) desc limit 1 | - |
| 20 | 用户出行用车 | correct | 未失败 | SELECT season, ROUND(SUM(CAST(REPLACE(avg_wait_time, '分', '') AS NUMERIC)), 2) AS total_w… | select 季节 from 滴滴打车出行 where 温度 > -10 group by 季节 order by sum ( 平均等待时间 ) asc limit 3 | - |
| 21 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.position FROM "f9e43ed98885410f".basketball_players bp LEFT JO… | select 中文名 , 场上位置 from 篮球运动员 where 词条id not in ( select 球员id from 比赛记录 ) | - |
| 22 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.age FROM "f9e43ed98885410f".basketball_players bp WHERE bp.pla… | select T2.中文名 , T2.年龄 from 生涯之最 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id | - |
| 23 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.position FROM "f9e43ed98885410f".basketball_players bp WHERE b… | select T2.中文名 , T2.场上位置 from 生涯之最 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id | - |
| 24 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "f9e43ed98885410f".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 25 | 运动员比赛记录 | partial | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "f9e43ed98885410f".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 26 | 运动员比赛记录 | partial | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "f9e43ed98885410f".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 27 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "f9e43ed98885410f".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 28 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.position, mr.season FROM "f9e43ed98885410f".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | - |
| 29 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.position, mr.season FROM "f9e43ed98885410f".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | - |
| 30 | 运动员比赛记录 | wrong | 检索失败 | SELECT bp.chinese_name, bp.position, mr.season FROM "f9e43ed98885410f".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | no_data=True |
| 31 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "0f3396611c7c47c4".enterprise e WHERE e.enterp… | select 中文名 , 法定代表人 from 企业 where 词条id not in ( select 企业id from 投资公司 ) | - |
| 32 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "0f3396611c7c47c4"."enterprise" e WHERE e.ente… | select 中文名 , 法定代表人 from 企业 where 词条id not in ( select 企业id from 企业融资 ) | - |
| 33 | 企业融资 | partial | 结果错误 | SELECT e.name, e.registered_capital FROM "0f3396611c7c47c4"."enterprise" e WHERE e.enterp… | select T2.中文名 , T2.注册资本 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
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

#### 案例 1：有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天

- 库：`各学校假期`｜判定：`wrong`｜理由：系统结果集为空，未返回金标中的‘黑龙江’，且系统回答‘未找到相关数据’，与金标结果不符。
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
- **根因**：跨库 RAG 检索/rerank 未命中（系统答「未找到相关数据」），属于被测真实行为｜有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天
- **修复方向**：优化数据集路由与召回（索引分片/rerank 阈值/路由提示词）

#### 案例 2：找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季

- 库：`运动员比赛记录`｜判定：`wrong`｜理由：系统结果集为空，未返回任何数据行，而金标结果非空，因此系统未能答出问题。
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

#### 案例 3：找到不属于动物园超过5个的城市，以及它们有哪些动物园

- 库：`中国景点`｜判定：`wrong`｜理由：系统结果集为空，而金标结果非空，未答出问题。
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

### SQL 生成失败（3 例）

#### 案例 4：在滴滴打车出行中，哪个季节平均温度低于人均打车次数高于0.01次的日子平均温度

- 库：`用户出行用车`｜判定：`wrong`｜理由：系统结果集为空且查询失败，未返回任何数据行，而金标结果非空。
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

- 库：`用户出行用车`｜判定：`wrong`｜理由：系统SQL执行失败导致结果集为空，而金标结果包含冬春夏秋四行，未答出问题。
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

- 库：`用户出行用车`｜判定：`wrong`｜理由：系统SQL执行失败（类型错误），虽返回空集但与金标空集含义不同，未能正确回答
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

- 库：`各学校假期`｜判定：`wrong`｜理由：金标结果集为空，而系统返回了广东、黑龙江两行数据，实质不符。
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

#### 案例 8：哪些大学假期的寒假天数小于等于所有大学假期的平均寒假天数

- 库：`各学校假期`｜判定：`wrong`｜理由：金标结果为空，但系统返回了哈工程和华南理工两所大学，结果集实质不符。
- **系统 SQL**：
```sql
SELECT university, winter_days
FROM "18bc73c33c9741e2"."university_holidays"
WHERE winter_days <= (SELECT AVG(winter_days) FROM "18bc73c33c9741e2"."university_holidays");
```
- **gold SQL**：
```sql
select 学校 from 大学假期 where 寒假天数 <= ( select avg ( 寒假天数 ) from 大学假期 )
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜哪些大学假期的寒假天数小于等于所有大学假期的平均寒假天数
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑

#### 案例 9：哪些大学假期的寒假天数大于等于所有重庆省大学的平均寒假天数，给出这些大学学校以及暑假天数

- 库：`各学校假期`｜判定：`partial`｜理由：系统结果学校集合{贵州师范大学,重庆邮电大学,湘潭大学}是金标结果{哈尔滨工程大学,贵州师范大学,华南理工大学,重庆邮电大学,湘潭大学}的真子集，且无错误值，属于部分回答
- **系统 SQL**：
```sql
SELECT u.university, u.summer_days
FROM "18bc73c33c9741e2".university_holidays u
WHERE u.winter_days >= (
    SELECT AVG(winter_days)
    FROM "18bc73c33c9741e2".university_holidays
    WHERE province = '重庆'
)
ORDER BY u.summer_days DESC;
```
- **gold SQL**：
```sql
select 学校 暑假天数 from 大学假期 where 寒假天数 >= ( select avg ( 寒假天数 ) from 大学假期 where 所属省份 = '重庆' )
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜哪些大学假期的寒假天数大于等于所有重庆省大学的平均寒假天数，给出这些大学学校以及暑假天数
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑
## 失败环节分析与修复方向

> 本章为 Task 8 人工复核后的环节分析。上方「典型案例」为 judge 自动生成（按环节各取前 3 例）；
> 本章按「问题 / 系统 SQL vs gold SQL 差异 / meta 标记 / 根因 / 修复方向」逐例给出，
> 其中受金标口径问题影响的案例以本章结论为准（详见下节「Task 8 抽查复核」）。

### 检索失败（7 题，选 3 例）

检索失败 7 题中，4 题（#8/#9/#49/#50）实为「金标空集 + 系统误报未找到」，判定 correct；
真实未命中（金标非空、系统空）仅 3 题：#7、#30、#45。

#### 案例 1：有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天（#7）

- 问题：有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天
- **系统 SQL**（已生成、结构完整，但终态空集 + 答「未找到相关数据」）：
```sql
SELECT province FROM "…".province_school_holidays
WHERE province IN ('上海','江苏','贵州','陕西','黑龙江')
GROUP BY province HAVING MAX(winter_days) > 35 AND AVG(winter_days + summer_days) <= 60
```
- **gold SQL**：`select 省份 from 各省中小学假期 where 寒假天数 > 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60`
- **差异点**：系统 SQL 语义与金标等价（还自带了候选省份列表，说明检索已命中数据），但被判定「未检索到匹配数据」——系统把「查询执行后空结果」统一表述为「检索无命中」，检索与空结果语义混淆。
- **meta 标记**：`no_data=True`
- **根因**：检索/空结果语义未区分（一句话）。
- **修复方向**：区分「检索无命中」与「查询执行后空结果」两种终态；检索侧检查 chunk/embedding 与 rerank 阈值（retrieve_top5 0.45）；另注本问金标结果（黑龙江）受 sqlite 文本比较伪影影响，重建金标后该问答案实为空集。

#### 案例 2：找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员…（#30）

- 问题：找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季
- **系统 SQL**：
```sql
SELECT bp.chinese_name, bp.position, mr.season
FROM "…".basketball_players bp JOIN "…".match_records mr ON bp.player_id = mr.player_id
WHERE mr.games_played > 40 AND CAST(REPLACE(bp.age,'岁','') AS INT) > 25
GROUP BY bp.chinese_name, bp.position, mr.season ORDER BY bp.chinese_name, mr.season
```
- **gold SQL**：`select T2.中文名, T2.场上位置, T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where T1.出场次数 > 40 and T2.年龄 >= 25`
- **差异点**：系统 SQL 结构上与金标等价，且对「年龄」做了单位剥离数值化（比金标更严谨），但系统终态空集 + 答「未找到相关数据」——检索/路由阶段未将该题路由到正确数据集，或 rerank 过滤掉了。
- **meta 标记**：`no_data=True`
- **根因**：跨库检索/rerank 未命中（真实未命中）。
- **修复方向**：优化数据集路由与召回（索引分片/rerank 阈值 0.45/路由提示词）。

#### 案例 3：找到不属于动物园超过5个的城市，以及它们有哪些动物园（#45）

- 问题：找到不属于动物园超过5个的城市，以及它们有哪些动物园
- **系统 SQL**：
```sql
SELECT z.city, z.zoo_name FROM "…".zoos z
WHERE z.city IN (SELECT city FROM "…".zoos GROUP BY city HAVING COUNT(zoo_id) > 5)
ORDER BY z.city, z.zoo_name
```
- **gold SQL**：`select 名称 from 动物园 where 所属城市 not in ( select 所属城市 from 动物园 group by 所属城市 having count ( * ) > 5 )`
- **差异点**：金标为 NOT IN（排除动物园超过 5 个的城市），系统为 IN（选取超过 5 个的城市），否定语义反向；且系统空集 + 答「未找到」，检索也未命中。本问金标无数值字面量比较，可靠。
- **meta 标记**：`no_data=True`
- **根因**：检索未命中 + 「不属于…超过 N 个」否定式解析缺陷。
- **修复方向**：检索召回优化；否定/排除类问题补 few-shot 与 prompt 约束。

### SQL 生成失败（8 题，选 3 例）

8 题全部集中在「用户出行用车」库（#11–#18），meta 均为 `no_data=True;sql_retried_error=True`，
`no_data_reason` 均为 PG 类型错误。共性根因：该库「温度 / 日订单数量 / 人均打车次数 / 平均等待时间」
列为带单位 varchar（数据形如 '30度'、'10万'、'0.01'、'3分'），系统未数值化即比较/聚合。

#### 案例 4：哪个季节平均温度低于人均打车次数高于0.01次的日子平均温度（#11）

- 问题：在滴滴打车出行中，哪个季节平均温度低于人均打车次数高于0.01次的日子平均温度
- **系统 SQL**：
```sql
SELECT season, AVG(temperature) AS avg_temperature FROM "…".didi_travel
WHERE avg_taxi_count > 0.01 GROUP BY season ORDER BY avg_temperature ASC LIMIT 1
```
- **gold SQL**：`select 季节 from 滴滴打车出行 group by 季节 having avg ( 温度 ) < ( select avg ( 温度 ) from 滴滴打车出行 where 人均打车次数 > 0.01 )`
- **差异点**：① 字段映射错误——系统直接用了不存在的语义字段 `avg_taxi_count`，应为「日订单数量 / 人均打车次数」的比值；② `AVG(temperature)` 在 varchar 列上聚合报类型错误。
- **meta 标记**：`no_data=True;sql_retried_error=True`（no_data_reason：`function avg(character varying) does not exist`）
- **根因**：字段映射偏差 + varchar 列聚合无类型转换。
- **修复方向**：说明书字段映射对齐（gold 列名→系统字段的映射表）；SQL 生成后做 schema 感知校验，数值化 cast 兜底（去单位再聚合）。

#### 案例 5：温度高于30度时每日每人打车次数加起来不高于1万单（#12）

- 问题：在滴滴打车出行中，有哪些季节在温度高于30度时，每日每人打车次数加起来不高于1万单
- **系统 SQL**：
```sql
SELECT season FROM "…".didi_travel WHERE temperature > 30
GROUP BY season HAVING SUM(avg_taxi_count) <= 10000 ORDER BY season
```
- **gold SQL**：`select 季节 from 滴滴打车出行 where 温度 > 30 group by 季节 having sum ( 日订单数量 / 人均打车次数 ) <= 10000`
- **差异点**：`temperature > 30` 在 varchar 列（'30度'）上比较报类型错误；聚合口径 `SUM(avg_taxi_count)` 也非金标的「日订单数量 / 人均打车次数」。
- **meta 标记**：`no_data=True;sql_retried_error=True`（no_data_reason：`operator does not exist: character varying > integer`）
- **根因**：varchar 列与数字直接比较缺类型转换 + 字段映射偏差。
- **修复方向**：数值化 cast 兜底（REPLACE 去单位 → CAST）；字段映射校验。

#### 案例 6：哪个季节每日打车平均等待时间最短（#14）

- 问题：在滴滴打车出行中，哪些季节每日打车平均等待时间最短
- **系统 SQL**：
```sql
SELECT season, ROUND(AVG(avg_wait_time), 2) AS avg_wait_time FROM "…".didi_travel
GROUP BY season ORDER BY avg_wait_time ASC LIMIT 1
```
- **gold SQL**：`select 季节 from 滴滴打车出行 group by 季节 order by avg ( 日订单数量 * 平均等待时间 ) asc limit 1`
- **差异点**：`avg_wait_time` 为 varchar（'3分'/'50分'），AVG 报类型错误；且聚合口径（日订单数量 × 平均等待时间）未实现，只对等待时间本身求均值。
- **meta 标记**：`no_data=True;sql_retried_error=True`（no_data_reason：`function avg(character varying) does not exist`）
- **根因**：varchar 列聚合缺数值化转换 + 口径偏差。
- **修复方向**：同案例 4/5——类型转换兜底 + 说明书口径映射；该题型（带单位数值列）补 few-shot。

> 小结：SQL 生成失败 8 题同型。两个根因：① 带单位 varchar 列不做 cast；② 字段映射偏差。
> 修复方向：SQL 生成前 schema 感知校验 + 数值化转换兜底 + 说明书字段映射强化。注意这 8 题的金标
> 同样受 sqlite 文本比较伪影影响（如 #12 金标 4 行 vs 官方 typed sqlite 1 行），重建金标后需重判。

### 结果错误（20 题，选 3 例）

20 题分两类：A. 系统 SQL 语义/逻辑真实错误（金标可靠）：#40/#41/#46/#10 等；
B. 判定受金标 sqlite 文本比较伪影影响：#2/#3/#5/#24/#27/#28/#29（数值比较题，详见下节复核结论）。

#### 案例 7：不属于景区最多的两个城市，给出其他城市的景区（#41）

- 问题：不属于景区最多的两个城市，给出其他城市的景区
- **系统 SQL**：
```sql
SELECT ss.scenic_spot_name, ss.city FROM "…".scenic_spots ss
WHERE ss.city NOT IN (SELECT city FROM "…".scenic_spots GROUP BY city ORDER BY COUNT(*) ASC LIMIT 2)
```
- **gold SQL**：`select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 order by count ( * ) desc limit 2 )`
- **差异点**：子查询排序方向反转——金标 `desc`（排除景区最多的 2 城），系统 `asc`（排除景区最少的 2 城）；输出列系统多带 city。系统结果 {故宫/北京、兵马俑/西安、宏村/黄山} 与金标 {承德避暑山庄、沧浪亭、故宫} 实质不同。
- **meta 标记**：无（正常执行）
- **根因**：「最多的两个城市」否定表达被解析成相反排序方向。
- **修复方向**：极值排除类题型补 few-shot；SQL 生成后对 ORDER BY 方向与否定语义做一致性校验。

#### 案例 8：找出不属于景区不到5个的城市（#46）

- 问题：找出不属于景区不到5个的城市，以及这些城市有哪些景区
- **系统 SQL**：
```sql
SELECT ss.city, ss.scenic_spot_name FROM "…".scenic_spots ss
WHERE ss.city IN (SELECT city FROM "…".scenic_spots GROUP BY city HAVING COUNT(scenic_spot_id) < 5)
```
- **gold SQL**：`select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 having count ( * ) < 5 )`
- **差异点**：否定反转——金标 NOT IN（排除景区少于 5 个的城市，结果为 0 行），系统 IN（选取少于 5 个的城市，返回 5 行）。「不属于…不到 5 个」双重否定被解析丢了一层。
- **meta 标记**：无（正常执行）
- **根因**：双重否定/排除语义解析错误。
- **修复方向**：否定句 prompt 约束 + 排除子查询语义校验。

#### 案例 9：融资额最多1000万时的企业信息（#40）

- 问题：在投资公司的融资额最多1000万时，给出企业的中文名以及企业的注册资本投资公司的投资公司
- **系统 SQL**：
```sql
SELECT e.name, e.registered_capital, ic.investor_name
FROM "…".enterprise e JOIN "…".enterprise_financing ef ON e.enterprise_id = ef.enterprise_id
JOIN "…".investment_company ic ON e.enterprise_id = ic.enterprise_id
WHERE ef.total_financing = '1000万'
```
- **gold SQL**：`select T2.中文名, T2.注册资本, T1.投资公司 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id where T1.融资额 < 10000000`
- **差异点**：① 口径错误——金标为数值上限比较 `融资额 < 10000000`（1000万 本身不满足），系统用字符串等值 `= '1000万'` 把等于也算入；② 系统额外 join 融资表与投资表，产生重复行（上门美甲 ×3）。
- **meta 标记**：无（正常执行）
- **根因**：数值字段以字符串等值代替数值比较 + join 未按实体去重。
- **修复方向**：数值口径统一（'1000万'→10^7 单位化比较）；join 结果按实体去重。

> 小结：结果错误 20 题中，金标可靠题（如 #41/#46/#40）的根因是排序方向、否定语义、数值口径与
> 去重逻辑；受金标伪影影响的 7 题（#2/#3/#5/#24/#27/#28/#29）系统 SQL 语义多与金标等价，
> 重建金标后正确率将显著提升（详见下节）。

### 其余环节

- 入库失败 0、空结果闸门 0、总结问题 0、超时 0：本次 50 题未触发；空结果闸门逻辑（`no_data`/`sql_retried_empty`）
  在检索失败与 SQL 生成失败题的终态文案中已隐式生效（系统答「未找到相关数据」），后续可显式化。

## Task 8 抽查复核（判定质量 10 题）

人工抽查 10 题（partial 5 题全部 + wrong 5 题），逐题对照 eval_results.json 中系统 SQL/结果集
（artifacts）与 gold SQL/结果集（本地 sqlite 执行）：

| # | 库 | 判定 | 复核结论（对照本次金标） | 备注 |
| --- | --- | --- | --- | --- |
| 4 | 各学校假期 | partial | 一致：系统 3 行 ⊂ 金标 5 行、无错误值 | 金标 5 行含 sqlite 类型伪影 2 行，数值语义下系统即正确答案 |
| 25 | 运动员比赛记录 | partial | 一致：系统 3 行 ⊂ 金标 5 行 | 同上，金标 5 行实为全表（伪影），数值语义下系统即正确答案 |
| 26 | 运动员比赛记录 | partial | 一致：系统 3 行 ⊂ 金标 5 行 | 数值语义下系统含 1 行多余（保罗 40 不满足 >40），应为 wrong |
| 33 | 企业融资 | partial | 一致：系统 4 行 = 金标去重后集合（金标 5 行含 1 重复行） | 去重边界，可接受 |
| 34 | 企业融资 | partial | 一致：同上 | 去重边界，可接受 |
| 2 | 各学校假期 | wrong | 一致：金标空 vs 系统 2 行 → wrong 规则吻合 | 数值语义下金标 5 行、系统 ⊂ → 应为 partial |
| 7 | 各学校假期 | wrong | 一致：金标 {黑龙江} vs 系统空 → wrong 规则吻合 | 金标为伪影，数值语义下答案即空集，系统空结果反而正确 |
| 11 | 用户出行用车 | wrong | 一致：系统 SQL 类型错误无结果，金标非空 | 金标同样受伪影影响，但系统确未答出，结论成立 |
| 24 | 运动员比赛记录 | wrong | 一致：金标空 vs 系统 {保罗} → wrong 规则吻合 | 数值语义下金标 3 行、系统 ⊂ → 应为 partial |
| 41 | 中国景点 | wrong | 一致：系统与金标结果集实质不同（排序方向反转） | 金标可靠，系统真实错误 |

**结论**：
1. 10 题判定与本次运行所用金标（as-executed）全部吻合，**未发现 LLM 裁判明显误判**，无需改 verdict。
2. 但其中 6 题（#2/#4/#7/#24/#25/#26）的金标结果本身受金标库类型伪影影响（见下节），
   按数值语义复核：#4/#25 系统答案即正确答案、#2/#24 应为 partial、#7 系统空结果正确、#26 仍 wrong。
   即「判定不可靠」的根因在**金标口径**而非裁判模型。

## 金标口径问题与已知局限

**金标 sqlite 类型伪影（本次测评最大局限）**：`db_gold.build_sqlite` 建表时列无类型声明
（BLOB affinity），CSV 全按 TEXT 入库；SQLite 对「文本列与数字字面量」的比较按存储类序
（任何 TEXT > 任何数字，TEXT < 数字恒假）而非数值语义。实测 `'30' >= 55` 为真、`'35' < 50` 为假。
- 影响面：50 题中 20 题金标 SQL 含「裸列 vs 数字字面量」比较；与 DuSQL 官方 typed sqlite
  （db_build/database/{库}/schema.sql 带类型）对照，**17/50 题金标结果不同**（其中 2 题仅为行序差异），
  集中在各学校假期（#2/#3/#5/#7/#8）、用户出行用车（#12/#18/#19/#20）、运动员比赛记录（#24–#30）。
- 判定影响：按官方 typed 金标重算，#3/#4/#5/#7/#25 由 wrong/partial 转 correct、#2/#24 转 partial、
  #19 由 correct 转 wrong（系统答 秋，typed 金标为 夏）——正确率约从 19/50（38%）变为 23/50（46%，
  #28/#29 尚依赖引擎语义，±2 题）。
- 残留歧义：DuSQL 数据本身带单位（'30度'、'35天'、'19岁'、'10万'），typed sqlite 对这类列仍按
  存储类序比较，与 MySQL 隐式转型语义不同；官方 typed sqlite 亦非完全可靠。
- **修复建议（T9）**：用官方 schema.sql（typed）重建金标库，对带单位列按 MySQL 语义做单位剥离
  cast（'30度'→30、'10万'→10^5），再重跑 judge.run 全量判定；同时将本次 23/50 的预估量级与
  单题翻案明细留档。

**裁判波动**：deepseek-v4-flash 推理模型 temperature=0 下三次全量跑 correct 数 19/18/19（差 1 题），
本报告取最后一次；建议后续用 fixed-seed + 多数投票，或改非推理模型。

**抽样边界**：本次人工抽查 10 题（partial 5 + wrong 5），correct 题未抽查；结合金标伪影影响面，
若做 T9 重判，建议全量 50 题复核一遍（成本 50 次 LLM 调用，约 10 万 token 量级）。
