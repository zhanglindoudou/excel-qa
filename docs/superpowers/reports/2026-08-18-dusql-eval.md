# DuSQL 测评报告（2026-08-18）

- 生成时间：2026-08-26 11:24:33
- 样本：5 库 × 10 题 = 50 题（gold SQL 全部经 sqlite 预校验可执行）
- 判定方式：LLM judge（deepseek-v4-flash，temperature=0，四分类 correct/partial/wrong/unclear）

## 总览

| 指标 | 值 |
| --- | --- |
| 正确率（correct / 分母） | 62.00%（31 / 50） |
| 分母（总题数 − unclear − gold_error） | 50 |
| 失败题数（各环节合计） | 25 |
| unclear（LLM 无法判定） | 0 |
| gold_error（gold SQL 执行失败/超时，剔除分母） | 0 |
| LLM 判定调用失败 | 0 |
| 信号归因失败但判定正确（检索失败且金标无数据） | 6 |

> 说明：deepseek-v4-flash 为推理模型，temperature=0 下同题复跑判定仍有小幅波动（三次全量跑 correct 数 19/18/19，差 1 题），本报告取最后一次全量结果。

## 环节分布

| 环节 | 失败数 | 占比（失败题） |
| --- | ---: | ---: |
| 入库失败 | 0 | 0.0% |
| 检索失败 | 0 | 0.0% |
| SQL 生成失败 | 0 | 0.0% |
| 空结果闸门 | 8 | 32.0% |
| 结果错误 | 17 | 68.0% |
| 总结问题 | 0 | 0.0% |
| 超时 | 0 | 0.0% |

## 每题明细

| # | 库 | 判定 | 归因 | 系统 SQL 摘要 | gold SQL 摘要 | meta |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 各学校假期 | correct | 未失败 | SELECT u.province FROM "c4f3656aace14fa3".university_holidays u GROUP BY u.province HAVIN… | select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) >= ( select avg ( 寒假天数 ) from 大学假… | - |
| 2 | 各学校假期 | partial | 结果错误 | SELECT u.province, MAX(u.winter_holiday_days) AS max_winter_days FROM "c4f3656aace14fa3".… | select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) <= ( select max ( 寒假天数 ) from 大学假… | - |
| 3 | 各学校假期 | correct | 未失败 | SELECT school FROM "c4f3656aace14fa3".university_holidays WHERE winter_holiday_days <= (S… | select 学校 from 大学假期 where 寒假天数 <= ( select avg ( 寒假天数 ) from 大学假期 ) | - |
| 4 | 各学校假期 | correct | 未失败 | SELECT school, summer_holiday_days FROM "c4f3656aace14fa3"."university_holidays" WHERE wi… | select 学校 暑假天数 from 大学假期 where 寒假天数 >= ( select avg ( 寒假天数 ) from 大学假期 where 所属省份 = '重庆' ) | - |
| 5 | 各学校假期 | correct | 未失败 | SELECT school, summer_holiday_days FROM "c4f3656aace14fa3"."university_holidays" WHERE wi… | select 学校 暑假天数 from 大学假期 where 寒假天数 < ( select avg ( 寒假天数 ) from 大学假期 where 所属省份 = '重庆' ) | - |
| 6 | 各学校假期 | correct | 未失败 | SELECT p.province FROM "c4f3656aace14fa3".province_school_holidays p WHERE CAST(REGEXP_RE… | select 省份 from 各省中小学假期 where 寒假天数 <= 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60 | - |
| 7 | 各学校假期 | correct | 空结果闸门 | SELECT province FROM "c4f3656aace14fa3".province_school_holidays WHERE CAST(REGEXP_REPLAC… | select 省份 from 各省中小学假期 where 寒假天数 > 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60 | no_data=True |
| 8 | 各学校假期 | correct | 空结果闸门 | SELECT u.province FROM "c4f3656aace14fa3".university_holidays u WHERE u.province IN ( SEL… | select 所属省份 from 大学假期 where 寒假天数 > 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) < 50 | no_data=True |
| 9 | 各学校假期 | correct | 空结果闸门 | SELECT u.province FROM "c4f3656aace14fa3".university_holidays u WHERE u.province IN ( SEL… | select 所属省份 from 大学假期 where 寒假天数 >= 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) <= 50 | no_data=True |
| 10 | 各学校假期 | wrong | 结果错误 | SELECT province, ROUND(AVG(CAST(REGEXP_REPLACE(winter_holiday_days, '[^0-9.\-]', '', 'g')… | select 省份 from 各省中小学假期 group by 省份 order by avg ( 寒假天数 + 暑假天数 ) desc limit 1 | - |
| 11 | 用户出行用车 | correct | 未失败 | SELECT season FROM "6c66ad8aacea4ed6".didi_trips WHERE CAST(REGEXP_REPLACE(temperature, '… | select 季节 from 滴滴打车出行 group by 季节 having avg ( 温度 ) < ( select avg ( 温度 ) from 滴滴打车出行 whe… | - |
| 12 | 用户出行用车 | wrong | 空结果闸门 | SELECT season FROM "6c66ad8aacea4ed6".didi_trips WHERE CAST(REGEXP_REPLACE(temperature, '… | select 季节 from 滴滴打车出行 where 温度 > 30 group by 季节 having sum ( 日订单数量 / 人均打车次数 ) <= 10000 | no_data=True |
| 13 | 用户出行用车 | wrong | 结果错误 | SELECT season FROM "6c66ad8aacea4ed6".didi_trips WHERE CAST(REGEXP_REPLACE(temperature, '… | select 季节 from 滴滴打车出行 where 温度 >= 30 group by 季节 having avg ( 日订单数量 / 人均打车次数 ) < 2 | - |
| 14 | 用户出行用车 | wrong | 结果错误 | SELECT season, ROUND(AVG(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUME… | select 季节 from 滴滴打车出行 group by 季节 order by avg ( 日订单数量 * 平均等待时间 ) asc limit 1 | - |
| 15 | 用户出行用车 | wrong | 结果错误 | SELECT season, ROUND(AVG(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUME… | select 季节 from 滴滴打车出行 group by 季节 order by avg ( 日订单数量 / 人均打车次数 ) desc limit 1 | - |
| 16 | 用户出行用车 | wrong | 结果错误 | SELECT season, ROUND(AVG(CAST(REGEXP_REPLACE(avg_distance_per_person, '[^0-9.\-]', '', 'g… | select 季节 from 共享单车出行 group by 季节 order by avg ( 人均骑车距离 / 人均骑车次数 ) desc limit 1 | - |
| 17 | 用户出行用车 | correct | 未失败 | SELECT season, ROUND(AVG(CAST(REGEXP_REPLACE(avg_distance_per_person, '[^0-9.\-]', '', 'g… | select 季节 from 共享单车出行 group by 季节 order by avg ( 人均骑车距离 / 人均骑车次数 ) asc limit 1 | - |
| 18 | 用户出行用车 | correct | 未失败 | SELECT season, AVG(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUMERIC)) … | select 季节 from 滴滴打车出行 where 温度 > -10 group by 季节 order by avg ( 平均等待时间 ) asc limit 1 | - |
| 19 | 用户出行用车 | correct | 未失败 | SELECT season, COUNT(*) AS cnt FROM "6c66ad8aacea4ed6".didi_trips WHERE CAST(REGEXP_REPLA… | select 季节 from 滴滴打车出行 where 温度 != -10 group by 季节 order by count ( * ) desc limit 1 | - |
| 20 | 用户出行用车 | correct | 未失败 | SELECT season, ROUND(SUM(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUME… | select 季节 from 滴滴打车出行 where 温度 > -10 group by 季节 order by sum ( 平均等待时间 ) asc limit 3 | - |
| 21 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.position FROM "9750084bbbd944cf".basketball_players bp WHERE b… | select 中文名 , 场上位置 from 篮球运动员 where 词条id not in ( select 球员id from 比赛记录 ) | - |
| 22 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age FROM "9750084bbbd944cf"."basketball_players" bp WHERE bp.p… | select T2.中文名 , T2.年龄 from 生涯之最 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id | - |
| 23 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.position FROM "9750084bbbd944cf"."basketball_players" bp WHERE… | select T2.中文名 , T2.场上位置 from 生涯之最 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id | - |
| 24 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.age, mr.season FROM "9750084bbbd944cf".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 25 | 运动员比赛记录 | correct | 未失败 | SELECT bp.chinese_name, bp.age, mr.season FROM "9750084bbbd944cf".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 26 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "9750084bbbd944cf".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 27 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.age, mr.season FROM "9750084bbbd944cf".match_records mr JOIN "… | select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where… | - |
| 28 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.position, mr.season FROM "9750084bbbd944cf".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | - |
| 29 | 运动员比赛记录 | wrong | 结果错误 | SELECT bp.chinese_name, bp.position, mr.season FROM "9750084bbbd944cf".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | - |
| 30 | 运动员比赛记录 | wrong | 空结果闸门 | SELECT bp.chinese_name, bp.position, mr.season FROM "9750084bbbd944cf".basketball_players… | select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id whe… | no_data=True |
| 31 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "c5357e198fba4b50".enterprise e WHERE e.enterp… | select 中文名 , 法定代表人 from 企业 where 词条id not in ( select 企业id from 投资公司 ) | - |
| 32 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "c5357e198fba4b50".enterprise e WHERE e.enterp… | select 中文名 , 法定代表人 from 企业 where 词条id not in ( select 企业id from 企业融资 ) | - |
| 33 | 企业融资 | partial | 结果错误 | SELECT e.name, e.registered_capital FROM "c5357e198fba4b50".enterprise e WHERE e.enterpri… | select T2.中文名 , T2.注册资本 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 34 | 企业融资 | correct | 未失败 | SELECT DISTINCT e.name, e.legal_representative FROM "c5357e198fba4b50".enterprise e JOIN … | select T2.中文名 , T2.法定代表人 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 35 | 企业融资 | wrong | 结果错误 | SELECT e.name, CAST(REGEXP_REPLACE(e.registered_capital, '[^0-9.\-]', '', 'g') AS NUMERIC… | select T2.中文名 , T2.注册资本 from 企业融资 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 36 | 企业融资 | correct | 未失败 | SELECT e.name, e.legal_representative FROM "c5357e198fba4b50".enterprise e WHERE e.enterp… | select T2.中文名 , T2.法定代表人 from 企业融资 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 37 | 企业融资 | correct | 未失败 | SELECT DISTINCT e.name, e.legal_representative FROM "c5357e198fba4b50"."enterprise" e JOI… | select T2.中文名 , T2.法定代表人 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 38 | 企业融资 | correct | 未失败 | SELECT e.name, e.registered_capital FROM "c5357e198fba4b50"."enterprise" e WHERE e.enterp… | select T2.中文名 , T2.注册资本 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 39 | 企业融资 | correct | 未失败 | SELECT e.name, e.registered_capital FROM "c5357e198fba4b50".enterprise e WHERE e.enterpri… | select T2.中文名 , T2.注册资本 from 企业融资 as T1 join 企业 as T2 on T1.企业id = T2.词条id | - |
| 40 | 企业融资 | wrong | 结果错误 | SELECT e.name AS 企业中文名, e.registered_capital AS 注册资本, ic.investment_company AS 投资公司 FROM … | select T2.中文名 , T2.注册资本 , T1.投资公司 from 投资公司 as T1 join 企业 as T2 on T1.企业id = T2.词条id wher… | - |
| 41 | 中国景点 | wrong | 结果错误 | SELECT sa.scenic_area_name, sa.city FROM "0a592d895d344e9a".scenic_areas sa WHERE sa.city… | select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 order by count ( … | - |
| 42 | 中国景点 | correct | 未失败 | SELECT unit_name, city FROM "0a592d895d344e9a".cultural_relic_protection_units WHERE city… | select 名称 from 重点文物保护单位 where 所属城市 not in ( select 所属城市 from 重点文物保护单位 group by 所属城市 order… | - |
| 43 | 中国景点 | wrong | 结果错误 | SELECT museum_name, city FROM "0a592d895d344e9a".museums WHERE city NOT IN ( SELECT city … | select 名称 from 博物馆 where 所属城市 not in ( select 所属城市 from 博物馆 group by 所属城市 order by count … | - |
| 44 | 中国景点 | correct | 空结果闸门 | SELECT station_type, station_name FROM "0a592d895d344e9a".transport_stations WHERE statio… | select 名称 from 交通站 where 类型 not in ( select 类型 from 交通站 group by 类型 having count ( * ) < … | no_data=True |
| 45 | 中国景点 | correct | 未失败 | SELECT z.city, z.zoo_name FROM "0a592d895d344e9a".zoos z WHERE z.city NOT IN ( SELECT cit… | select 名称 from 动物园 where 所属城市 not in ( select 所属城市 from 动物园 group by 所属城市 having count ( … | - |
| 46 | 中国景点 | correct | 空结果闸门 | SELECT sa.scenic_area_name, sa.city, sa.scenic_area_id FROM "0a592d895d344e9a".scenic_are… | select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 having count ( * … | no_data=True |
| 47 | 中国景点 | correct | 未失败 | SELECT ap.park_name FROM "0a592d895d344e9a".amusement_parks ap WHERE ap.city NOT IN ( SEL… | select 名称 from 游乐园 where 所属城市 not in ( select 所属城市 from 游乐园 group by 所属城市 having count ( … | - |
| 48 | 中国景点 | correct | 未失败 | SELECT scenic_area_name, ROUND(CAST(REGEXP_REPLACE(peak_ticket_price, '[^0-9.\-]', '', 'g… | select 名称 , 旺季门票价格 - 淡季门票价格 from 景区 where 旺季门票价格 - 淡季门票价格 <= 30 | - |
| 49 | 中国景点 | wrong | 结果错误 | SELECT sa.scenic_area_name, sa.city FROM "0a592d895d344e9a".scenic_areas sa WHERE sa.scen… | select 名称 , 所属城市 from 景区 where 词条id not in ( select 景区id from 临近景区 ) | - |
| 50 | 中国景点 | correct | 空结果闸门 | SELECT sa.scenic_area_name, sa.city FROM "0a592d895d344e9a".scenic_areas sa JOIN "0a592d8… | select T2.所属城市 , T2.名称 from 景区景点 as T1 join 景区 as T2 on T1.景区id = T2.词条id group by T1.景区i… | no_data=True |

## 典型案例

### 空结果闸门（3 例）

#### 案例 1：在滴滴打车出行中，有哪些季节在温度高于30度时， 每日每人打车次数加起来不高于1万单

- 库：`用户出行用车`｜判定：`wrong`｜理由：系统结果集为空，而金标结果包含“夏”，未答出任何数据。
- **系统 SQL**：
```sql
SELECT season
FROM "6c66ad8aacea4ed6".didi_trips
WHERE CAST(REGEXP_REPLACE(temperature, '[^0-9.\-]', '', 'g') AS NUMERIC) > 30
GROUP BY season
HAVING SUM(CAST(REGEXP_REPLACE(daily_order_count, '[^0-9.\-]', '', 'g') AS NUMERIC)) <= 10000
```
- **gold SQL**：
```sql
select 季节 from 滴滴打车出行 where 温度 > 30 group by 季节 having sum ( 日订单数量 / 人均打车次数 ) <= 10000
```
- **根因**：查询结果为空被闸门拦截（no_data），SQL 过滤条件可能过严｜在滴滴打车出行中，有哪些季节在温度高于30度时， 每日每人打车次数加起来不高于1万单
- **修复方向**：核对 gold SQL 与系统 SQL 的过滤语义，放宽误判条件

#### 案例 2：找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季

- 库：`运动员比赛记录`｜判定：`wrong`｜理由：系统结果集为空，未返回任何数据，而金标结果有2行数据，系统未找到相关数据，属于实质不符。
- **系统 SQL**：
```sql
SELECT bp.chinese_name, bp.position, mr.season
FROM "9750084bbbd944cf".basketball_players bp
JOIN "9750084bbbd944cf".match_records mr ON bp.player_id = mr.player_id
WHERE mr.games_played > 40
  AND CAST(REGEXP_REPLACE(bp.age, '[^0-9.\-]', '', 'g') AS NUMERIC) > 25
GROUP BY bp.chinese_name, bp.position, mr.season
ORDER BY bp.chinese_name, mr.season
```
- **gold SQL**：
```sql
select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on T1.球员id = T2.词条id where T1.出场次数 > 40 and T2.年龄 >= 25
```
- **根因**：查询结果为空被闸门拦截（no_data），SQL 过滤条件可能过严｜找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季
- **修复方向**：核对 gold SQL 与系统 SQL 的过滤语义，放宽误判条件

#### 案例 3：有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天

- 库：`各学校假期`｜判定：`correct`｜理由：系统结果集与金标结果集均为空，系统回答“未找到相关数据”与空结果一致，语义等价。
- **系统 SQL**：
```sql
SELECT province
FROM "c4f3656aace14fa3".province_school_holidays
WHERE CAST(REGEXP_REPLACE(winter_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC) > 35
GROUP BY province
HAVING AVG(CAST(REGEXP_REPLACE(winter_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC) + CAST(REGEXP_REPLACE(summer_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC)) <= 60
```
- **gold SQL**：
```sql
select 省份 from 各省中小学假期 where 寒假天数 > 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60
```
- **根因**：查询结果为空被闸门拦截（no_data），SQL 过滤条件可能过严｜有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天
- **修复方向**：核对 gold SQL 与系统 SQL 的过滤语义，放宽误判条件

### 结果错误（3 例）

#### 案例 4：哪些省其大学平均寒假放假天数小于或等于暑假少于50天的大学里最多的寒假天数

- 库：`各学校假期`｜判定：`partial`｜理由：系统结果只命中了金标5省中的广东、黑龙江，缺少湖南、贵州、重庆，且无错误省份，属于部分正确。
- **系统 SQL**：
```sql
SELECT u.province, MAX(u.winter_holiday_days) AS max_winter_days
FROM "c4f3656aace14fa3"."university_holidays" u
WHERE u.province IN (
    SELECT u2.province
    FROM "c4f3656aace14fa3"."university_holidays" u2
    WHERE u2.summer_holiday_days < 50
    GROUP BY u2.province
    HAVING AVG(u2.winter_holiday_days) <= 50
)
GROUP BY u.province
ORDER BY max_winter_days DESC;
```
- **gold SQL**：
```sql
select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) <= ( select max ( 寒假天数 ) from 大学假期 where 暑假天数 < 50 )
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜哪些省其大学平均寒假放假天数小于或等于暑假少于50天的大学里最多的寒假天数
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑

#### 案例 5：哪些省份的中小学假期平均最多

- 库：`各学校假期`｜判定：`wrong`｜理由：系统结果集包含金标外的江苏、陕西等非最大值省份，且列结构不同，整体结果集与金标不等价；虽然回答称上海最长，但SQL结果集实质不符。
- **系统 SQL**：
```sql
SELECT province, ROUND(AVG(CAST(REGEXP_REPLACE(winter_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC) + CAST(REGEXP_REPLACE(summer_holiday_days, '[^0-9.\-]', '', 'g') AS NUMERIC)), 2) AS avg_total_holiday_days
FROM "c4f3656aace14fa3".province_school_holidays
GROUP BY province
ORDER BY avg_total_holiday_days DESC;
```
- **gold SQL**：
```sql
select 省份 from 各省中小学假期 group by 省份 order by avg ( 寒假天数 + 暑假天数 ) desc limit 1
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜哪些省份的中小学假期平均最多
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑

#### 案例 6：在滴滴打车出行中，有哪些季节在温度不低于30度时， 平均每日每人打车低于2次

- 库：`用户出行用车`｜判定：`wrong`｜理由：金标结果为空，系统却返回“夏”，结果集实质不符。
- **系统 SQL**：
```sql
SELECT season
FROM "6c66ad8aacea4ed6".didi_trips
WHERE CAST(REGEXP_REPLACE(temperature, '[^0-9.\-]', '', 'g') AS NUMERIC) >= 30
  AND avg_trips_per_person < 2
GROUP BY season
ORDER BY season;
```
- **gold SQL**：
```sql
select 季节 from 滴滴打车出行 where 温度 >= 30 group by 季节 having avg ( 日订单数量 / 人均打车次数 ) < 2
```
- **根因**：系统 SQL 逻辑与问题语义存在偏差，结果集实质不符｜在滴滴打车出行中，有哪些季节在温度不低于30度时， 平均每日每人打车低于2次
- **修复方向**：针对该题型补 few-shot 样例，或校验聚合/过滤逻辑
