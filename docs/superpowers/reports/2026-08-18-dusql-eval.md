# DuSQL 测评报告（2026-08-18）

- 生成时间：2026-08-20 14:47:36
- 样本：5 库 × 10 题 = 50 题（gold SQL 全部经 sqlite 预校验可执行）
- 判定方式：LLM judge（deepseek-v4-flash，temperature=0，四分类 correct/partial/wrong/unclear）

## 总览

| 指标 | 值 |
| --- | --- |
| 正确率（correct / 分母） | 54.00%（27 / 50） |
| 分母（总题数 − unclear − gold_error） | 50 |
| 失败题数（各环节合计） | 28 |
| unclear（LLM 无法判定） | 0 |
| gold_error（gold SQL 执行失败/超时，剔除分母） | 0 |
| LLM 判定调用失败 | 0 |
| 信号归因失败但判定正确（检索失败且金标无数据） | 5 |

> 说明：deepseek-v4-flash 为推理模型，temperature=0 下同题复跑判定仍有小幅波动（三次全量跑 correct 数 19/18/19，差 1 题），本报告取最后一次全量结果。

## 环节分布

| 环节 | 失败数 | 占比（失败题） |
| --- | ---: | ---: |
| 入库失败 | 0 | 0.0% |
| 检索失败 | 0 | 0.0% |
| SQL 生成失败 | 2 | 7.1% |
| 空结果闸门 | 6 | 21.4% |
| 结果错误 | 20 | 71.4% |
| 总结问题 | 0 | 0.0% |
| 超时 | 0 | 0.0% |

## 每题明细

| # | 库 | 判定 | 归因 | 系统 SQL 摘要 | gold SQL 摘要 | meta |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 各学校假期 | correct | 未失败 | SELECT u.province FROM "4dbee1858ba14146".university_holidays u GROUP BY u.province HAVIN… | select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) >= ( select avg ( 寒假天数 ) from 大学假… | - |
| 2 | 各学校假期 | partial | 结果错误 | SELECT u.province, MAX(u.winter_holiday_days) AS max_winter_days FROM "4dbee1858ba14146".… | select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) <= ( select max ( 寒假天数 ) from 大学假… | - |
| 3 | 各学校假期 | correct | 未失败 | SELECT school FROM "4dbee1858ba14146".university_holidays WHERE winter_holiday_days <= (S… | select 学校 from 大学假期 where 寒假天数 <= ( select avg ( 寒假天数 ) from 大学假期 ) | - |
| 4 | 各学校假期 | correct | 未失败 | SELECT school, summer_holiday_days FROM "4dbee1858ba14146".university_holidays WHERE wint… | select 学校 暑假天数 from 大学假期 where 寒假天数 >= ( select avg ( 寒假天数 ) from 大学假期 where 所属省份 = '重庆' ) | - |
| 5 | 各学校假期 | correct | 未失败 | SELECT school, summer_holiday_days FROM "4dbee1858ba14146".university_holidays WHERE wint… | select 学校 暑假天数 from 大学假期 where 寒假天数 < ( select avg ( 寒假天数 ) from 大学假期 where 所属省份 = '重庆' ) | - |
| 6 | 各学校假期 | correct | 未失败 | SELECT DISTINCT province FROM ( SELECT province FROM "4dbee1858ba14146".primary_secondary… | select 省份 from 各省中小学假期 where 寒假天数 <= 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60 | - |
| 7 | 各学校假期 | correct | 空结果闸门 | SELECT DISTINCT province FROM ( SELECT province FROM "4dbee1858ba14146".primary_secondary… | select 省份 from 各省中小学假期 where 寒假天数 > 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60 | no_data=True |
| 8 | 各学校假期 | correct | SQL 生成失败 | SELECT u.province FROM "4dbee1858ba14146".university_holidays u WHERE u.province IN ( SEL… | select 所属省份 from 大学假期 where 寒假天数 > 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) < 50 | sql_retried_error=True |
| 9 | 各学校假期 | wrong | SQL 生成失败 | SELECT u.province FROM "4dbee1858ba14146".university_holidays u WHERE u.province IN ( SEL… | select 所属省份 from 大学假期 where 寒假天数 >= 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) <= 50 | no_data=True;sql_retried_error=True |
| 10 | 各学校假期 | wrong | 结果错误 | SELECT province, ROUND(AVG(CAST(REPLACE(winter_holiday_days, '天', '') AS NUMERIC) + CAST(… | select 省份 from 各省中小学假期 group by 省份 order by avg ( 寒假天数 + 暑假天数 ) desc limit 1 | - |
| 11 | 用户出行用车 | partial | 结果错误 | SELECT season FROM "0d3d02f301f04afd"."ride_hailing_trips" WHERE CAST(REPLACE(temperature… | select 季节 from 滴滴打车出行 group by 季节 having avg ( 温度 ) < ( select avg ( 温度 ) from 滴滴打车出行 whe… | - |
| 12 | 用户出行用车 | wrong | 空结果闸门 | SELECT season FROM "0d3d02f301f04afd".ride_hailing_trips WHERE CAST(REPLACE(temperature, … | select 季节 from 滴滴打车出行 where 温度 > 30 group by 季节 having sum ( 日订单数量 / 人均打车次数 ) <= 10000 | no_data=True |
| 13 | 用户出行用车 | wrong | 结果错误 | SELECT season FROM "0d3d02f301f04afd".ride_hailing_trips WHERE CAST(REPLACE(temperature, … | select 季节 from 滴滴打车出行 where 温度 >= 30 group by 季节 having avg ( 日订单数量 / 人均打车次数 ) < 2 | - |
| 14 | 用户出行用车 | wrong | 结果错误 | SELECT season, ROUND(AVG(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUME… | select 季节 from 滴滴打车出行 group by 季节 order by avg ( 日订单数量 * 平均等待时间 ) asc limit 1 | sql_retried_error=True |
| 15 | 用户出行用车 | wrong | 结果错误 | SELECT season, ROUND(AVG(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUME… | select 季节 from 滴滴打车出行 group by 季节 order by avg ( 日订单数量 / 人均打车次数 ) desc limit 1 | sql_retried_error=True |
| 16 | 用户出行用车 | wrong | 结果错误 | SELECT season, ROUND(AVG(CAST(REGEXP_REPLACE(avg_bike_distance, '[^0-9.\-]', '', 'g') AS … | select 季节 from 共享单车出行 group by 季节 order by avg ( 人均骑车距离 / 人均骑车次数 ) desc limit 1 | sql_retried_error=True |
| 17 | 用户出行用车 | correct | 未失败 | SELECT season, ROUND(AVG(CAST(REGEXP_REPLACE(avg_bike_distance, '[^0-9.\-]', '', 'g') AS … | select 季节 from 共享单车出行 group by 季节 order by avg ( 人均骑车距离 / 人均骑车次数 ) asc limit 1 | sql_retried_error=True |
| 18 | 用户出行用车 | correct | 未失败 | SELECT season, ROUND(AVG(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUME… | select 季节 from 滴滴打车出行 where 温度 > -10 group by 季节 order by avg ( 平均等待时间 ) asc limit 1 | sql_retried_error=True |
| 19 | 用户出行用车 | correct | 未失败 | SELECT season, COUNT(*) AS cnt FROM "0d3d02f301f04afd".ride_hailing_trips WHERE CAST(REPL… | select 季节 from 滴滴打车出行 where 温度 != -10 group by 季节 order by count ( * ) desc limit 1 | - |
| 20 | 用户出行用车 | correct | 未失败 | SELECT season, ROUND(SUM(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUME… | select 季节 from 滴滴打车出行 where 温度 > -10 group by 季节 order by sum ( 平均等待时间 ) asc limit 3 | sql_retried_error=True |
| 21 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.position FROM "79f10986dd524d32".basketball_players bp WHERE b… | select 中文名 , 场上位置 from 篮球运动员 where 词条id not in ( select 球员id from 比赛记录 ) | - |
| 22 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age FROM "79f10986dd524d32"."basketball_players" bp WHERE bp.p… | select T2.中文名 , T2.年龄 from 生涯之最 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id | - |
| 23 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.position FROM "79f10986dd524d32"."basketball_players" bp WHERE… | select T2.中文名 , T2.场上位置 from 生涯之最 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id | - |
| 24 | 运动员比赛记录 | partial | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "79f10986dd524d32".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 25 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.age, mr.season FROM "79f10986dd524d32".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 26 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "79f10986dd524d32".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 27 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "79f10986dd524d32".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 28 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.position, mr.season FROM "79f10986dd524d32".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | - |
| 29 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.position, mr.season FROM "79f10986dd524d32".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | - |
| 30 | 运动员比赛记录 | wrong | 空结果闸门 | SELECT bp.chinese_name, bp.position, mr.season FROM "79f10986dd524d32".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | no_data=True |
| 31 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "5f9c5cb97d5a4271".enterprise e WHERE e.enterp… | select 中文名 , 法定代表人 from 企业 where 词条id not in ( select 企业id from 投资公司 ) | - |
| 32 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "5f9c5cb97d5a4271".enterprise e WHERE e.enterp… | select 中文名 , 法定代表人 from 企业 where 词条id not in ( select 企业id from 企业融资 ) | - |
| 33 | 企业融资 | partial | 结果错误 | SELECT e.name, e.registered_capital FROM "5f9c5cb97d5a4271"."enterprise" e WHERE e.enterp… | select T2.中文名 , T2.注册资本 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 34 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "5f9c5cb97d5a4271"."enterprise" e WHERE e.ente… | select T2.中文名 , T2.法定代表人 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 35 | 企业融资 | correct | 未失败 | SELECT e.name, e.registered_capital FROM "5f9c5cb97d5a4271"."enterprise" e WHERE e.enterp… | select T2.中文名 , T2.注册资本 from 企业融资 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 36 | 企业融资 | partial | 结果错误 | SELECT e.name, e.legal_representative FROM "5f9c5cb97d5a4271"."enterprise" e WHERE e.ente… | select T2.中文名 , T2.法定代表人 from 企业融资 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 37 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "5f9c5cb97d5a4271"."enterprise" e WHERE e.ente… | select T2.中文名 , T2.法定代表人 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 38 | 企业融资 | correct | 未失败 | SELECT e.name, e.registered_capital FROM "5f9c5cb97d5a4271"."enterprise" e WHERE e.enterp… | select T2.中文名 , T2.注册资本 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 39 | 企业融资 | correct | 未失败 | SELECT e.name, e.registered_capital FROM "5f9c5cb97d5a4271"."enterprise" e WHERE e.enterp… | select T2.中文名 , T2.注册资本 from 企业融资 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 40 | 企业融资 | wrong | 结果错误 | SELECT e.name AS 企业中文名, e.registered_capital AS 注册资本, ic.investor_name AS 投资公司 FROM "5f9c… | select T2.中文名 , T2.注册资本 , T1.投资公司 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id wher… | sql_retried_error=True |
| 41 | 中国景点 | wrong | 结果错误 | SELECT sa.scenic_area_name FROM "6583576448624973".scenic_areas sa WHERE sa.city NOT IN (… | select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 order by count ( … | - |
| 42 | 中国景点 | correct | 未失败 | SELECT city, site_name FROM "6583576448624973".protected_sites WHERE city NOT IN ( SELECT… | select 名称 from 重点文物保护单位 where 所属城市 not in ( select 所属城市 from 重点文物保护单位 group by 所属城市 order… | - |
| 43 | 中国景点 | wrong | 结果错误 | SELECT museum_name, city FROM "6583576448624973".museums WHERE city NOT IN ( SELECT city … | select 名称 from 博物馆 where 所属城市 not in ( select 所属城市 from 博物馆 group by 所属城市 order by count … | - |
| 44 | 中国景点 | correct | 空结果闸门 | SELECT station_type, station_name FROM "6583576448624973"."transport_stations" WHERE stat… | select 名称 from 交通站 where 类型 not in ( select 类型 from 交通站 group by 类型 having count ( * ) < … | no_data=True |
| 45 | 中国景点 | correct | 未失败 | SELECT z.city, z.zoo_name FROM "6583576448624973"."zoos" z WHERE z.city NOT IN ( SELECT c… | select 名称 from 动物园 where 所属城市 not in ( select 所属城市 from 动物园 group by 所属城市 having count ( … | - |
| 46 | 中国景点 | wrong | 结果错误 | SELECT sa.city, sa.scenic_area_name FROM "6583576448624973".scenic_areas sa WHERE sa.city… | select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 having count ( * … | - |
| 47 | 中国景点 | correct | 未失败 | SELECT ap.city, ap.park_name FROM "6583576448624973".amusement_parks ap WHERE ap.city NOT… | select 名称 from 游乐园 where 所属城市 not in ( select 所属城市 from 游乐园 group by 所属城市 having count ( … | - |
| 48 | 中国景点 | correct | 未失败 | SELECT scenic_area_name, (peak_ticket_price - off_peak_ticket_price) AS price_difference … | select 名称 , 旺季门票价格 - 淡季门票价格 from 景区 where 旺季门票价格 - 淡季门票价格 <= 30 | - |
| 49 | 中国景点 | correct | 空结果闸门 | SELECT sa.scenic_area_name, sa.city FROM "6583576448624973".scenic_areas sa WHERE sa.scen… | select 名称 , 所属城市 from 景区 where 词条id not in ( select 景区id from 临近景区 ) | no_data=True |
| 50 | 中国景点 | correct | 空结果闸门 | SELECT sa.scenic_area_name, sa.city FROM "6583576448624973".scenic_areas sa JOIN ( SELECT… | select T2.所属城市 , T2.名称 from 景区景点 as T1 join 景区 as T2 on T1.景区id = T2.词条id group by T1.景区i… | no_data=True |

## 典型案例

### SQL 生成失败（2 例）

#### 案例 1：有大学寒假不低于30天的那些省份中，哪些省所有大学寒暑假加起来平均不超过50天

- 库：`各学校假期`｜判定：`wrong`｜理由：系统SQL执行失败，未返回有效结果，不能与金标空结果视为语义等价。
- **系统 SQL**：
```sql
SELECT u.province
FROM "4dbee1858ba14146".university_holidays u
WHERE u.province IN (
    SELECT p.province
    FROM "4dbee1858ba14146".primary_secondary_school_holidays p
    WHERE CAST(REGEXP_REPLACE(p.winter_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC) >= 30
)
GROUP BY u.province
HAVING AVG(CAST(REGEXP_REPLACE(u.winter_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC) + CAST(REGEXP_REPLACE(u.summer_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC)) <= 50
```
- **gold SQL**：
```sql
select 所属省份 from 大学假期 where 寒假天数 >= 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) <= 50
```
- **根因**：生成的 SQL 存在类型/语法错误（如 varchar 列上 AVG），重试仍失败且无结果｜有大学寒假不低于30天的那些省份中，哪些省所有大学寒暑假加起来平均不超过50天
- **修复方向**：执行前做 schema 感知校验与类型转换兜底（cast 为数值再聚合）

#### 案例 2：有大学寒假多于30天的那些省份中，哪些省所有大学寒暑假加起来平均低于50天

- 库：`各学校假期`｜判定：`correct`｜理由：金标和系统结果集均为空，系统回答与结果一致，语义等价。
- **系统 SQL**：
```sql
SELECT u.province
FROM "4dbee1858ba14146".university_holidays u
WHERE u.province IN (
    SELECT p.province
    FROM "4dbee1858ba14146".primary_secondary_school_holidays p
    WHERE CAST(REGEXP_REPLACE(CAST(p.winter_holiday_days AS TEXT), '[^0-9.\-]', '', 'g') AS NUMERIC) > 30
)
GROUP BY u.province
HAVING AVG(CAST(REGEXP_REPLACE(CAST(u.winter_holiday_days AS TEXT), '[^0-9.\-]', '', 'g') AS NUMERIC) + CAST(REGEXP_REPLACE(CAST(u.summer_holiday_days AS TEXT), '[^0-9.\-]', '', 'g') AS NUMERIC)) < 50
```
- **gold SQL**：
```sql
select 所属省份 from 大学假期 where 寒假天数 > 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) < 50
```
- **根因**：生成的 SQL 存在类型/语法错误（如 varchar 列上 AVG），重试仍失败且无结果｜有大学寒假多于30天的那些省份中，哪些省所有大学寒暑假加起来平均低于50天
- **修复方向**：执行前做 schema 感知校验与类型转换兜底（cast 为数值再聚合）

### 空结果闸门（3 例）

#### 案例 3：在滴滴打车出行中，有哪些季节在温度高于30度时， 每日每人打车次数加起来不高于1万单

- 库：`用户出行用车`｜判定：`wrong`｜理由：系统结果集为空，而金标结果非空（夏），未答出问题。
- **系统 SQL**：
```sql
SELECT season
FROM "0d3d02f301f04afd".ride_hailing_trips
WHERE CAST(REPLACE(temperature, '度', '') AS NUMERIC) > 30
GROUP BY season
HAVING SUM(CAST(REPLACE(daily_order_count, '单', '') AS NUMERIC)) <= 10000
```
- **gold SQL**：
```sql
select 季节 from 滴滴打车出行 where 温度 > 30 group by 季节 having sum ( 日订单数量 / 人均打车次数 ) <= 10000
```
- **根因**：查询结果为空被闸门拦截（no_data），SQL 过滤条件可能过严｜在滴滴打车出行中，有哪些季节在温度高于30度时， 每日每人打车次数加起来不高于1万单
- **修复方向**：核对 gold SQL 与系统 SQL 的过滤语义，放宽误判条件

#### 案例 4：找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季

- 库：`运动员比赛记录`｜判定：`wrong`｜理由：系统结果集为空，而金标结果有2行，未检索到任何数据，与金标不符。
- **系统 SQL**：
```sql
SELECT bp.chinese_name, bp.position, mr.season
FROM "79f10986dd524d32".basketball_players bp
JOIN "79f10986dd524d32".match_records mr ON bp.player_id = mr.player_id
WHERE mr.games_played > 40
  AND CAST(REPLACE(bp.age, '岁', '') AS NUMERIC) > 25
GROUP BY bp.chinese_name, bp.position, mr.season
```
- **gold SQL**：
```sql
select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where T1.出场次数 > 40 and T2.年龄 >= 25
```
- **根因**：查询结果为空被闸门拦截（no_data），SQL 过滤条件可能过严｜找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季
- **修复方向**：核对 gold SQL 与系统 SQL 的过滤语义，放宽误判条件

#### 案例 5：有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天

- 库：`各学校假期`｜判定：`correct`｜理由：系统结果集为空与金标结果集为空一致，系统回答与结果集相符。
- **系统 SQL**：
```sql
SELECT DISTINCT province
FROM (
    SELECT province
    FROM "4dbee1858ba14146".primary_secondary_school_holidays
    WHERE CAST(REGEXP_REPLACE(winter_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC) > 35
    GROUP BY province
    HAVING AVG(CAST(REGEXP_REPLACE(winter_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC) + CAST(REGEXP_REPLACE(summer_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC)) <= 60
) t
```
- **gold SQL**：
```sql
select 省份 from 各省中小学假期 where 寒假天数 > 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60
```
- **根因**：查询结果为空被闸门拦截（no_data），SQL 过滤条件可能过严｜有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天
- **修复方向**：核对 gold SQL 与系统 SQL 的过滤语义，放宽误判条件

### 结果错误（3 例）

#### 案例 6：哪些省其大学平均寒假放假天数小于或等于暑假少于50天的大学里最多的寒假天数

- 库：`各学校假期`｜判定：`partial`｜理由：系统返回的省份集合{湖南,广东,黑龙江}是金标省份集合{广东,湖南,贵州,重庆,黑龙江}的严格子集，缺少贵州和重庆，且多出最大寒假天数列，但未包含错误省份。
- **系统 SQL**：
```sql
SELECT u.province, MAX(u.winter_holiday_days) AS max_winter_days
FROM "4dbee1858ba14146"."university_holidays" u
WHERE u.province IN (
    SELECT u2.province
    FROM "4dbee1858ba14146"."university_holidays" u2
    WHERE u2.summer_holiday_days < 50
    GROUP BY u2.province
    HAVING AVG(u2.winter_holiday_days) <= (
        SELECT MAX(u3.winter_holiday_days)
        FROM "4dbee1858ba14146"."university_holidays" u3
        WHERE u3.summer_holiday_days < 50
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

#### 案例 7：哪些省份的中小学假期平均最多

- 库：`各学校假期`｜判定：`wrong`｜理由：系统结果集返回所有省份的平均假期数据，与金标仅返回最高省份'上海'不一致，且列结构不同，因此结果集不等价。
- **系统 SQL**：
```sql
SELECT province, ROUND(AVG(CAST(REPLACE(winter_holiday_days, '天', '') AS NUMERIC) + CAST(REPLACE(summer_holiday_days, '天', '') AS NUMERIC)), 2) AS avg_total_holiday_days
FROM "4dbee1858ba14146".primary_secondary_school_holidays
GROUP BY province
ORDER BY avg_total_holiday_days DESC
```
- **gold SQL**：
```sql
select 省份 from 各省中小学假期 group by 省份 order by avg ( 寒假天数 + 暑假天数 ) desc limit 1
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜哪些省份的中小学假期平均最多
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑

#### 案例 8：在滴滴打车出行中，哪个季节平均温度低于人均打车次数高于0.01次的日子平均温度

- 库：`用户出行用车`｜判定：`partial`｜理由：系统结果集只返回了冬季，是金标结果（冬、春、秋）的子集且没有错误值，但遗漏了春季和秋季。
- **系统 SQL**：
```sql
SELECT season
FROM "0d3d02f301f04afd"."ride_hailing_trips"
WHERE CAST(REPLACE(temperature, '度', '') AS NUMERIC) < (
    SELECT AVG(CAST(REPLACE(temperature, '度', '') AS NUMERIC))
    FROM "0d3d02f301f04afd"."ride_hailing_trips"
    WHERE avg_ride_trips > 0.01
)
GROUP BY season
ORDER BY AVG(CAST(REPLACE(temperature, '度', '') AS NUMERIC)) ASC
LIMIT 1
```
- **gold SQL**：
```sql
select 季节 from 滴滴打车出行 group by 季节 having avg ( 温度 ) < ( select avg ( 温度 ) from 滴滴打车出行 where 人均打车次数 > 0.01 )
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜在滴滴打车出行中，哪个季节平均温度低于人均打车次数高于0.01次的日子平均温度
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑
