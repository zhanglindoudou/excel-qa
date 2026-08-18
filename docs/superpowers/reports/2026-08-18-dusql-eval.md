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
