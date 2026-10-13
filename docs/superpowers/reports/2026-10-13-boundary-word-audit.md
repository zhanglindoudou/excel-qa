# 边界模糊词全量梳理与测评对照（DuSQL）

> 生成时间：2026-10-13。数据源：DuSQL train+dev 共 20641 题 + 本系统测评 50 题。

## 一、DuSQL 全量「边界词 → gold 算子」分布

统计口径：问题含该词且紧跟数字，gold SQL 对该数字（或其万/亿换算值）做比较时所用的算子。已区分「不X」否定前缀。

| 边界词 | 样本数 | 主导算子(占比) | 次多 | 自然中文语义 | 是否标准统一 |
|---|---|---|---|---|---|
| 最多 | 276 | <= (67%) | < (32%) | ≤(含) | ❌ 67%≤ vs 32%< |
| 最少 | 171 | > (72%) | >= (22%) | ≥(含) | ❌ 72%> vs 22%≥ |
| 最低 | 1 | >= (100%) | - | ≥ | 样本仅1 |
| 最高 | 1 | <= (100%) | - | ≤?存疑 | 样本仅1 |
| 至少 | 256 | >= (94%) | < (1%) | ≥ | ✅ ≥94% |
| 至多 | 1 | <= (100%) | - | ≤ | 样本仅1 |
| 不到 | 325 | < (86%) | <= (7%) | < | ✅ <86% |
| 超过 | 595 | > (90%) | >= (3%) | > | ✅ >90% |
| 高于 | 101 | > (92%) | >= (6%) | > | ✅ >92% |
| 低于 | 220 | < (94%) | <= (3%) | < | ⚠️ <49% vs ≥44%(否定歧义) |
| 不足 | 9 | < (100%) | - | < | ✅ <100% |
| 不止 | 277 | > (79%) | <= (6%) | > | ✅ >79% |
| 不超过 | 621 | <= (94%) | < (1%) | ≤ | ✅ ≤94% |
| 不低于 | 206 | >= (90%) | <= (6%) | ≥ | ✅ ≥90% |
| 不少于 | 640 | >= (90%) | < (5%) | ≥ | ✅ ≥90% |
| 不小于 | 541 | >= (95%) | < (2%) | ≥ | ✅ ≥95% |
| 不大于 | 489 | <= (95%) | > (1%) | ≤ | ✅ ≤95% |

## 二、本系统测评中所有含边界词的题（题目 / 金标 / 系统回答）

### 1. [各学校假期] 判定=correct ｜ 边界词：最多
- **题目**：哪些省其大学平均寒假放假天数小于或等于暑假少于50天的大学里最多的寒假天数
- **金标SQL**：`select 所属省份 from 大学假期 group by 所属省份 having avg ( 寒假天数 ) <= ( select max ( 寒假天数 ) from 大学假期 where 暑假天数 < 50 )`
- **金标结果**：[['广东'], ['湖南'], ['贵州'], ['重庆'], ['黑龙江']]
- **系统SQL**：`SELECT province FROM "b6b95067d08c4e34"."university_holidays" GROUP BY province HAVING AVG(winter_vacation_days) <= (SELECT MAX(winter_vacation_days) FROM "b6b95067d08c4e34"."university_holidays" WHERE summer_vacation_days < 50)`
- **系统回答**：符合条件（暑假放假天数少于50天）的高校中，寒假放假天数最多的省份包括：黑龙江、湖南、广东、贵州、重庆。

需要说明的是，本次查询仅返回了省份名称，未包含各省的寒假平均放假天数及具体排名，因此无法提供各省高校寒假时长的具体数值对比。

### 2. [各学校假期] 判定=correct ｜ 边界词：超过、不超过
- **题目**：有学校寒假不超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天
- **金标SQL**：`select 省份 from 各省中小学假期 where 寒假天数 <= 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60`
- **金标结果**：[['黑龙江']]
- **系统SQL**：`SELECT province FROM "b6b95067d08c4e34"."k12_school_holidays" GROUP BY province HAVING SUM(CASE WHEN winter_vacation_days <= 35 THEN 1 ELSE 0 END) > 0    AND AVG(winter_vacation_days + summer_vacation_days) <= 60`
- **系统回答**：符合条件（寒假天数不超过35天，且寒假与暑假合计平均天数不超过60天）的省份是：黑龙江。

### 3. [各学校假期] 判定=correct ｜ 边界词：超过、不超过
- **题目**：有学校寒假超过35天的省份里，有哪些省份寒暑假加起来平均天数不超过60天
- **金标SQL**：`select 省份 from 各省中小学假期 where 寒假天数 > 35 group by 省份 having avg ( 寒假天数 + 暑假天数 ) <= 60`
- **金标结果**：[]
- **系统SQL**：`SELECT province FROM "b6b95067d08c4e34"."k12_school_holidays" GROUP BY province HAVING MAX(winter_vacation_days) > 35    AND AVG(winter_vacation_days + summer_vacation_days) <= 60`
- **系统回答**：未找到相关数据：查询执行成功，但没有找到符合条件的数据。

### 4. [各学校假期] 判定=correct ｜ 边界词：低于
- **题目**：有大学寒假多于30天的那些省份中，哪些省所有大学寒暑假加起来平均低于50天
- **金标SQL**：`select 所属省份 from 大学假期 where 寒假天数 > 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) < 50`
- **金标结果**：[]
- **系统SQL**：`SELECT province FROM "b6b95067d08c4e34"."university_holidays" GROUP BY province HAVING SUM(winter_vacation_days) > 30    AND AVG(winter_vacation_days + summer_vacation_days) < 50`
- **系统回答**：未找到相关数据：查询执行成功，但没有找到符合条件的数据。

### 5. [各学校假期] 判定=correct ｜ 边界词：超过、低于、不超过、不低于
- **题目**：有大学寒假不低于30天的那些省份中，哪些省所有大学寒暑假加起来平均不超过50天
- **金标SQL**：`select 所属省份 from 大学假期 where 寒假天数 >= 30 group by 所属省份 having avg ( 寒假天数 + 暑假天数 ) <= 50`
- **金标结果**：[]
- **系统SQL**：`SELECT province FROM "b6b95067d08c4e34"."university_holidays" GROUP BY province HAVING SUM(winter_vacation_days) >= 30    AND AVG(winter_vacation_days + summer_vacation_days) <= 50`
- **系统回答**：未找到相关数据：查询执行成功，但没有找到符合条件的数据。

### 6. [各学校假期] 判定=correct ｜ 边界词：最多
- **题目**：哪些省份的中小学假期平均最多
- **金标SQL**：`select 省份 from 各省中小学假期 group by 省份 order by avg ( 寒假天数 + 暑假天数 ) desc limit 1`
- **金标结果**：[['上海']]
- **系统SQL**：`SELECT province, ROUND(AVG(winter_vacation_days + summer_vacation_days), 2) AS avg_total_days FROM "b6b95067d08c4e34"."k12_school_holidays" GROUP BY province ORDER BY avg_total_days DESC, province COLLATE "C" DESC LIMIT 1`
- **系统回答**：根据统计，各省份中小学寒暑假假期天数平均最多的地区是上海，平均假期总时长为95.00天。

### 7. [用户出行用车] 判定=correct ｜ 边界词：高于、低于
- **题目**：在滴滴打车出行中，哪个季节平均温度低于人均打车次数高于0.01次的日子平均温度
- **金标SQL**：`select 季节 from 滴滴打车出行 group by 季节 having avg ( 温度 ) < ( select avg ( 温度 ) from 滴滴打车出行 where 人均打车次数 > 0.01 )`
- **金标结果**：[['冬'], ['春'], ['秋']]
- **系统SQL**：`SELECT season FROM "ec70f74b03cf424a"."didi_taxi_travel" GROUP BY season HAVING AVG(CAST(REGEXP_REPLACE(temperature, '[^0-9.\-]', '', 'g') AS NUMERIC)) < (   SELECT AVG(CAST(REGEXP_REPLACE(temperature, '[^0-9.\-]', '', 'g') AS NUMERIC))   FROM "ec70f74b03cf424a"."didi_taxi_travel"   WHERE avg_taxi_count > 0.01 )`
- **系统回答**：符合条件的季节有：冬季、春季、秋季。

### 8. [用户出行用车] 判定=wrong ｜ 边界词：高于
- **题目**：在滴滴打车出行中，有哪些季节在温度高于30度时， 每日每人打车次数加起来不高于1万单
- **金标SQL**：`select 季节 from 滴滴打车出行 where 温度 > 30 group by 季节 having sum ( 日订单数量 / 人均打车次数 ) <= 10000`
- **金标结果**：[['夏']]
- **系统SQL**：`SELECT season FROM "ec70f74b03cf424a"."didi_taxi_travel" WHERE CAST(REGEXP_REPLACE(temperature, '[^0-9.\-]', '', 'g') AS NUMERIC) > 30 GROUP BY season HAVING SUM(CAST(REGEXP_REPLACE(daily_order_count, '[^0-9.\-]', '', 'g') AS NUMERIC)) <= 10000`
- **系统回答**：未找到相关数据：查询执行成功，但没有找到符合条件的数据。

### 9. [用户出行用车] 判定=wrong ｜ 边界词：低于、不低于
- **题目**：在滴滴打车出行中，有哪些季节在温度不低于30度时， 平均每日每人打车低于2次
- **金标SQL**：`select 季节 from 滴滴打车出行 where 温度 >= 30 group by 季节 having avg ( 日订单数量 / 人均打车次数 ) < 2`
- **金标结果**：[]
- **系统SQL**：`SELECT season FROM "ec70f74b03cf424a"."didi_taxi_travel" WHERE CAST(REGEXP_REPLACE(temperature, '[^0-9.\-]', '', 'g') AS NUMERIC) >= 30 GROUP BY season HAVING AVG(avg_taxi_count) < 2`
- **系统回答**：高温天气（温度不低于30度）下，平均每日每人打车次数低于2次的季节为：**夏季**。

在查询结果中，仅夏季满足该条件，其他季节未出现符合高温且日均打车次数低于2次的情况。

### 10. [用户出行用车] 判定=correct ｜ 边界词：不止
- **题目**：温度不止-10度的嘀嘀打车出行中，哪个季节的平均等待时间的平均值最小
- **金标SQL**：`select 季节 from 滴滴打车出行 where 温度 > -10 group by 季节 order by avg ( 平均等待时间 ) asc limit 1`
- **金标结果**：[['夏']]
- **系统SQL**：`SELECT season, AVG(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUMERIC)) AS avg_wait FROM "ec70f74b03cf424a"."didi_taxi_travel" WHERE CAST(REGEXP_REPLACE(temperature, '[^0-9.\-]', '', 'g') AS NUMERIC) > -10 GROUP BY season ORDER BY avg_wait ASC LIMIT 1`
- **系统回答**：在气温超过零下10度的条件下，平均等待时间最小的季节是**夏季**，其平均等待时间均值为 **50.00**（单位与原始数据一致）。

其他季节（春、秋、冬）的平均等待时间未在本次查询结果中返回，因此无法提供对比数据。

### 11. [用户出行用车] 判定=correct ｜ 边界词：最多
- **题目**：在嘀嘀打车出行中，哪个季节的温度不是-10度的情况最多
- **金标SQL**：`select 季节 from 滴滴打车出行 where 温度 != -10 group by 季节 order by count ( * ) desc limit 1`
- **金标结果**：[['夏']]
- **系统SQL**：`SELECT season, COUNT(*) AS cnt FROM "ec70f74b03cf424a"."didi_taxi_travel" WHERE CAST(REGEXP_REPLACE(temperature, '[^0-9.\-]', '', 'g') AS NUMERIC) <> -10 GROUP BY season ORDER BY cnt DESC LIMIT 1`
- **系统回答**：在嘀嘀打车/滴滴出行平台的出行订单数据中，温度不等于零下10度的情况出现次数最多的季节是**夏季**，共出现 **1** 次。

### 12. [用户出行用车] 判定=correct ｜ 边界词：不止
- **题目**：温度不止-10度时，哪些季节的平均等待时间加起来排在后3名
- **金标SQL**：`select 季节 from 滴滴打车出行 where 温度 > -10 group by 季节 order by sum ( 平均等待时间 ) asc limit 3`
- **金标结果**：[['夏']]
- **系统SQL**：`SELECT season, ROUND(SUM(CAST(REGEXP_REPLACE(avg_wait_time, '[^0-9.\-]', '', 'g') AS NUMERIC)), 2) AS total_wait FROM "ec70f74b03cf424a"."didi_taxi_travel" WHERE CAST(REGEXP_REPLACE(temperature, '[^0-9.\-]', '', 'g') AS NUMERIC) > -10 GROUP BY season ORDER BY total_wait ASC LIMIT 3`
- **系统回答**：温度超过-10度的记录中，按季节分组统计平均等待时间合计，排名在后3名的季节仅查询到1个：夏季，平均等待时间合计为50.00。

### 13. [运动员比赛记录] 判定=wrong ｜ 边界词：最多
- **题目**：在比赛记录的出场次数最多40时，给出篮球运动员的中文名以及篮球运动员的年龄比赛记录的赛季
- **金标SQL**：`select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on 比赛记录.球员id == 篮球运动员.词条id where T1.出场次数 <= 40`
- **金标结果**：[['詹姆斯', '35岁', '2005-06赛季'], ['库里', '19岁', '2007-08赛季'], ['保罗', '30岁', '2010-2011赛季']]
- **系统SQL**：`SELECT "b8977886035e48a5"."player_profile"."chinese_name", "b8977886035e48a5"."player_profile"."age", "b8977886035e48a5"."match_records"."season" FROM "b8977886035e48a5"."match_records" JOIN "b8977886035e48a5"."player_profile" ON "b8977886035e48a5"."match_records"."player_id" = "b8977886035e48a5"."player_profile"."entry_id" WHERE "b8977886035e48a5"."match_records"."appearance_count" <= 40`
- **系统回答**：查询到3名出场次数不超过40场的篮球运动员：

| 中文名 | 年龄 | 赛季 |
|--------|------|------|
| 库里 | 19岁 | 2007-08赛季 |
| 保罗 | 30岁 | 2010-2011赛季 |
| 詹姆斯 | 35岁 | 2005-06赛季 |

### 14. [运动员比赛记录] 判定=correct ｜ 边界词：至少
- **题目**：在比赛记录的出场次数至少40时，给出篮球运动员的中文名以及篮球运动员的年龄比赛记录的赛季
- **金标SQL**：`select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on 比赛记录.球员id == 篮球运动员.词条id where T1.出场次数 >= 40`
- **金标结果**：[['保罗', '30岁', '2010-2011赛季'], ['威斯布鲁克', '25岁', '2011-2012赛季'], ['威斯布鲁克', '25岁', '2017-2018赛季']]
- **系统SQL**：`SELECT DISTINCT pp.chinese_name, pp.age, mr.season FROM "b8977886035e48a5"."match_records" mr JOIN "b8977886035e48a5"."player_profile" pp ON mr.player_id = pp.entry_id WHERE mr.appearance_count >= 40`
- **系统回答**：符合出场次数至少40场的篮球运动员比赛记录如下：

- 保罗，30岁，2010-2011赛季
- 威斯布鲁克，25岁，2011-2012赛季
- 威斯布鲁克，25岁，2017-2018赛季

共找到3条记录。

### 15. [运动员比赛记录] 判定=correct ｜ 边界词：最少
- **题目**：在比赛记录的出场次数最少40时，给出篮球运动员的中文名以及篮球运动员的年龄比赛记录的赛季
- **金标SQL**：`select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on 比赛记录.球员id == 篮球运动员.词条id where T1.出场次数 > 40`
- **金标结果**：[['威斯布鲁克', '25岁', '2011-2012赛季'], ['威斯布鲁克', '25岁', '2017-2018赛季']]
- **系统SQL**：`SELECT p.chinese_name, p.age, m.season FROM "b8977886035e48a5"."match_records" m JOIN "b8977886035e48a5"."player_profile" p ON m.player_id = p.entry_id WHERE m.appearance_count > 40`
- **系统回答**：出场次数至少40场的篮球运动员查询结果如下：

- 威斯布鲁克，年龄25岁，赛季：2017-2018赛季
- 威斯布鲁克，年龄25岁，赛季：2011-2012赛季

共找到2条比赛记录，均为球员威斯布鲁克。

### 16. [运动员比赛记录] 判定=wrong ｜ 边界词：最多
- **题目**：在比赛记录的出场次数最多40时，给出篮球运动员的中文名以及篮球运动员的年龄比赛记录的赛季
- **金标SQL**：`select T2.中文名 , T2.年龄 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on 比赛记录.球员id == 篮球运动员.词条id where T1.出场次数 < 40`
- **金标结果**：[['詹姆斯', '35岁', '2005-06赛季'], ['库里', '19岁', '2007-08赛季']]
- **系统SQL**：`SELECT "b8977886035e48a5"."player_profile"."chinese_name", "b8977886035e48a5"."player_profile"."age", "b8977886035e48a5"."match_records"."season" FROM "b8977886035e48a5"."match_records" JOIN "b8977886035e48a5"."player_profile" ON "b8977886035e48a5"."match_records"."player_id" = "b8977886035e48a5"."player_profile"."entry_id" WHERE "b8977886035e48a5"."match_records"."appearance_count" <= 40`
- **系统回答**：符合条件的篮球运动员有以下3位：

| 中文名 | 年龄 | 赛季 |
|--------|------|------|
| 库里 | 19岁 | 2007-08赛季 |
| 保罗 | 30岁 | 2010-2011赛季 |
| 詹姆斯 | 35岁 | 2005-06赛季 |

以上球员的出场次数均不超过40次。

### 17. [运动员比赛记录] 判定=wrong ｜ 边界词：不到
- **题目**：出场次数不到40场，且年龄不到25岁的篮球运动员的中文名字是什么，以及在场上是什么位置，以及属于什么赛季
- **金标SQL**：`select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on 比赛记录.球员id == 篮球运动员.词条id where T1.出场次数 < 40 and T2.年龄 <= 25`
- **金标结果**：[]
- **系统SQL**：`SELECT pp.chinese_name, pp.position, mr.season FROM "b8977886035e48a5"."match_records" mr JOIN "b8977886035e48a5"."player_profile" pp ON mr.player_id = pp.entry_id WHERE mr.appearance_count < 40   AND CAST(REGEXP_REPLACE(pp.age, '[^0-9.\-]', '', 'g') AS NUMERIC) < 25`
- **系统回答**：符合条件的篮球运动员有1位：库里，场上位置为控球后卫，所属赛季为2007-08赛季。

### 18. [运动员比赛记录] 判定=wrong ｜ 边界词：不到
- **题目**：给出出场次数少于40场，且年龄不到25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季
- **金标SQL**：`select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on 比赛记录.球员id == 篮球运动员.词条id where T1.出场次数 < 40 and T2.年龄 < 25`
- **金标结果**：[]
- **系统SQL**：`SELECT DISTINCT pp.chinese_name, pp.position, mr.season FROM "b8977886035e48a5"."match_records" mr JOIN "b8977886035e48a5"."player_profile" pp ON mr.player_id = pp.entry_id WHERE mr.appearance_count < 40   AND CAST(REGEXP_REPLACE(pp.age, '[^0-9.\-]', '', 'g') AS NUMERIC) < 25`
- **系统回答**：出场次数少于40场且年龄不到25岁的篮球运动员中，找到1位：库里，场上位置为控球后卫，所属赛季为2007-08赛季。

### 19. [运动员比赛记录] 判定=wrong ｜ 边界词：不止
- **题目**：找到比赛出场次数不止40场，且年龄不止25岁的篮球运动员的中文名字，以及在场上是什么位置，属于什么赛季
- **金标SQL**：`select T2.中文名 , T2.场上位置 , T1.赛季 from 比赛记录 as T1 join 篮球运动员 as T2 on 比赛记录.球员id == 篮球运动员.词条id where T1.出场次数 > 40 and T2.年龄 >= 25`
- **金标结果**：[['威斯布鲁克', '小前锋', '2011-2012赛季'], ['威斯布鲁克', '小前锋', '2017-2018赛季']]
- **系统SQL**：`SELECT DISTINCT pp.chinese_name, pp.position, mr.season FROM "b8977886035e48a5"."match_records" mr JOIN "b8977886035e48a5"."player_profile" pp ON mr.player_id = pp.entry_id WHERE mr.appearance_count > 40   AND CAST(REGEXP_REPLACE(pp.age, '[^0-9.\-]', '', 'g') AS NUMERIC) > 25`
- **系统回答**：未找到相关数据：查询执行成功，但没有找到符合条件的数据。

### 20. [企业融资] 判定=wrong ｜ 边界词：最多
- **题目**：在投资公司的融资额最多1000万时，给出企业的中文名以及企业的注册资本投资公司的投资公司
- **金标SQL**：`select T2.中文名 , T2.注册资本 , T1.投资公司 from 投资公司 as T1 join 企业 as T2 on 投资公司.企业id == 企业.词条id where T1.融资额 < 10000000`
- **金标结果**：[]
- **系统SQL**：`SELECT e.enterprise_name, e.registered_capital, ic.investor_name FROM "e2f6a350d76344bf"."investment_company" ic JOIN "e2f6a350d76344bf"."enterprise" e ON ic.enterprise_id = e.enterprise_id WHERE CAST(REGEXP_REPLACE(ic.investment_amount, '[^0-9.\-]', '', 'g') AS NUMERIC) <= 10000000`
- **系统回答**：共找到5条符合条件的企业融资记录，具体如下：

| 企业中文名称 | 注册资本 | 投资公司 |
|---|---|---|
| 上门美甲有限公司 | 1000万 | IDG资本 |
| 蓦然认知 | 100万 | 深创投 |
| 转转二手 | 1000万 | 红杉资本 |
| 独角兽 | 100万 | 今日资本 |
| 转转二手 | 1000万 | 经纬中国 |

其中，转转二手对应两家投资公司（红杉资本、经纬中国）。

### 21. [中国景点] 判定=correct ｜ 边界词：最多
- **题目**：不属于景区最多的两个城市，给出其他城市的景区
- **金标SQL**：`select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 order by count ( * ) desc limit 2 )`
- **金标结果**：[['承德避暑山庄'], ['沧浪亭'], ['故宫']]
- **系统SQL**：`SELECT name, city FROM "34753e4232ea4fae"."scenic_spot" WHERE city NOT IN (SELECT city FROM "34753e4232ea4fae"."scenic_spot" GROUP BY city ORDER BY COUNT(*) DESC, city COLLATE "C" DESC LIMIT 2)`
- **系统回答**：景区数量不属于最多的两个城市中，共找到3个景区，分布如下：

- 承德市：承德避暑山庄
- 苏州市：沧浪亭
- 北京市：故宫

以上为各城市对应的景区明细。

### 22. [中国景点] 判定=correct ｜ 边界词：最少
- **题目**：不属于重点文物保护单位最少的两个城市，其他城市的重点文物保护单位有哪些
- **金标SQL**：`select 名称 from 重点文物保护单位 where 所属城市 not in ( select 所属城市 from 重点文物保护单位 group by 所属城市 order by count ( * ) asc limit 2 )`
- **金标结果**：[['周口关帝庙'], ['龙门石窟'], ['白马寺']]
- **系统SQL**：`SELECT name FROM "34753e4232ea4fae"."key_cultural_relic" WHERE city NOT IN (SELECT city   FROM "34753e4232ea4fae"."key_cultural_relic"   GROUP BY city ORDER BY COUNT(*) ASC, city COLLATE "C" ASC LIMIT 2)`
- **系统回答**：除重点文物保护单位数量最少的两个城市外，其他城市的重点文物保护单位名单如下：

- 周口关帝庙
- 龙门石窟
- 白马寺

以上共 3 处。

### 23. [中国景点] 判定=wrong ｜ 边界词：最少
- **题目**：不属于博物馆最少的两个城市，给出其他城市的博物馆
- **金标SQL**：`select 名称 from 博物馆 where 所属城市 not in ( select 所属城市 from 博物馆 group by 所属城市 order by count ( * ) desc limit 2 )`
- **金标结果**：[['台北故宫博物馆'], ['河南博物院']]
- **系统SQL**：`SELECT name, city FROM "34753e4232ea4fae"."museum" WHERE city NOT IN (SELECT city FROM "34753e4232ea4fae"."museum" GROUP BY city ORDER BY COUNT(*) ASC, city COLLATE "C" ASC LIMIT 2)`
- **系统回答**：博物馆数量最少的两个城市之外，其他城市的博物馆信息如下：

| 博物馆名称 | 城市 |
|---|---|
| 故宫博物院 | 北京 |
| 中国国家博物馆 | 北京 |
| 陕西历史博物馆 | 陕西 |

共查询到 3 条博物馆记录，涉及北京和陕西两个城市。

### 24. [中国景点] 判定=correct ｜ 边界词：不少于
- **题目**：给出交通站不少于五个的类型，以及这些类型的交通站
- **金标SQL**：`select 名称 from 交通站 where 类型 not in ( select 类型 from 交通站 group by 类型 having count ( * ) < 5 )`
- **金标结果**：[]
- **系统SQL**：`SELECT station_type, name FROM "34753e4232ea4fae"."transport_station" WHERE station_type IN (SELECT station_type FROM "34753e4232ea4fae"."transport_station" GROUP BY station_type HAVING COUNT(*) >= 5) ORDER BY station_type, name`
- **系统回答**：未找到相关数据：查询执行成功，但没有找到符合条件的数据。

### 25. [中国景点] 判定=correct ｜ 边界词：超过
- **题目**：找到不属于动物园超过5个的城市，以及它们有哪些动物园
- **金标SQL**：`select 名称 from 动物园 where 所属城市 not in ( select 所属城市 from 动物园 group by 所属城市 having count ( * ) > 5 )`
- **金标结果**：[['广州番禺长隆'], ['北京动物园'], ['上海动物园'], ['南京动物园'], ['重庆动物园']]
- **系统SQL**：`SELECT z.city, z.name FROM "34753e4232ea4fae"."zoo" z WHERE z.city NOT IN (   SELECT city   FROM "34753e4232ea4fae"."zoo"   GROUP BY city   HAVING COUNT(*) > 5 )`
- **系统回答**：根据查询结果，以下城市及其动物园名称如下：

- 广州：广州番禺长隆
- 北京：北京动物园
- 上海：上海动物园
- 南京：南京动物园
- 重庆：重庆动物园

需要说明的是，本次查询结果中未包含各城市的动物园数量统计，因此无法提供动物园数量超过5个的城市清单及对应数量。

### 26. [中国景点] 判定=correct ｜ 边界词：不到
- **题目**：找出不属于景区不到5个的城市，以及这些城市有哪些景区
- **金标SQL**：`select 名称 from 景区 where 所属城市 not in ( select 所属城市 from 景区 group by 所属城市 having count ( * ) < 5 )`
- **金标结果**：[]
- **系统SQL**：`SELECT s.city, s.name FROM "34753e4232ea4fae"."scenic_spot" s WHERE s.city NOT IN (   SELECT city FROM "34753e4232ea4fae"."scenic_spot"   GROUP BY city   HAVING COUNT(*) < 5 )`
- **系统回答**：未找到相关数据：查询执行成功，但没有找到符合条件的数据。

### 27. [中国景点] 判定=correct ｜ 边界词：超过
- **题目**：给出不属于游乐园超过5个的城市，这些城市有哪些游乐园
- **金标SQL**：`select 名称 from 游乐园 where 所属城市 not in ( select 所属城市 from 游乐园 group by 所属城市 having count ( * ) > 5 )`
- **金标结果**：[['香港迪士尼乐园'], ['广州长隆欢乐世界'], ['上海迪士尼乐园'], ['北京欢乐谷'], ['常州中华恐龙园']]
- **系统SQL**：`SELECT ap.city, ap.name FROM "34753e4232ea4fae"."amusement_park" ap WHERE ap.city NOT IN (   SELECT city   FROM "34753e4232ea4fae"."amusement_park"   GROUP BY city   HAVING COUNT(*) > 5 )`
- **系统回答**：根据查询结果，未找到游乐园数量超过5个的城市。返回的5条记录均为游乐园数量不超过5个的城市及其代表游乐园，具体如下：

- 香港：香港迪士尼乐园
- 广州：广州长隆欢乐世界
- 上海：上海迪士尼乐园
- 北京：北京欢乐谷
- 常州：常州中华恐龙园

因此，无法提供游乐园数量超过5个的城市及其游乐园清单。

### 28. [中国景点] 判定=correct ｜ 边界词：超过、不超过
- **题目**：哪些景区其淡旺季票价差额不超过30元？给出这些景区和实际的票价差额。
- **金标SQL**：`select 名称 , 旺季门票价格 - 淡季门票价格 from 景区 where 旺季门票价格 - 淡季门票价格 <= 30`
- **金标结果**：[['宏村', 16], ['沧浪亭', 5], ['秦始皇兵马俑', 20], ['故宫', 20]]
- **系统SQL**：`SELECT name, ROUND(peak_ticket_price - off_peak_ticket_price, 2) AS price_diff FROM "34753e4232ea4fae"."scenic_spot" WHERE peak_ticket_price - off_peak_ticket_price <= 30`
- **系统回答**：符合淡旺季票价差额不超过30元的景区如下：

- 宏村：差额16.00元
- 沧浪亭：差额5.00元
- 秦始皇兵马俑：差额20.00元
- 故宫：差额20.00元

### 29. [中国景点] 判定=correct ｜ 边界词：不少于
- **题目**：在景区的景点中，给出景点不少于5个的景区及所在城市
- **金标SQL**：`select T2.所属城市 , T2.名称 from 景区景点 as T1 join 景区 as T2 on 景区景点.景区id == 景区.词条id group by T1.景区id having count ( * ) >= 5`
- **金标结果**：[]
- **系统SQL**：`SELECT ss.name, ss.city FROM "34753e4232ea4fae"."scenic_spot_attraction" ssa JOIN "34753e4232ea4fae"."scenic_spot" ss ON ssa.scenic_spot_id = ss.entry_id GROUP BY ss.name, ss.city HAVING COUNT(ssa.attraction_id) >= 5`
- **系统回答**：未找到相关数据：查询执行成功，但没有找到符合条件的数据。

## 三、按边界词汇总测评命中（本批 50 题内）

| 边界词 | 出现次数 | 判对 | 判错 |
|---|---|---|---|
| 最多 | 7 | 4 | 3 |
| 超过 | 6 | 6 | 0 |
| 不超过 | 4 | 4 | 0 |
| 低于 | 4 | 3 | 1 |
| 不止 | 3 | 2 | 1 |
| 最少 | 3 | 2 | 1 |
| 不到 | 3 | 1 | 2 |
| 不低于 | 2 | 1 | 1 |
| 高于 | 2 | 1 | 1 |
| 不少于 | 2 | 2 | 0 |
| 至少 | 1 | 1 | 0 |

含边界词的测评题总数：**29**（占 50 题的 58%）
