-- ============================================================
-- SpecFinder — готовые запросы для клиента БД
-- Откройте файл specfinder.db в DBeaver / DB Browser for SQLite
-- и выполняйте эти запросы.
-- ============================================================


-- 1. Где использовалась конкретная деталь (по обозначению)
SELECT * FROM v_where_used
WHERE "Обозначение" LIKE '%ПНЕВМО.700000.000-193%';


-- 2. Где использовалась деталь по части наименования
SELECT * FROM v_where_used
WHERE "Наименование" LIKE '%Плита%';


-- 3. Полный состав конкретной сборки
SELECT * FROM v_spec_content
WHERE "Родитель" = 'ШКАФ.600000.000-75'
ORDER BY "Раздел", "Обозначение";


-- 4. Все материалы во всех спецификациях
SELECT * FROM v_where_used
WHERE "Раздел" = 'Материалы';


-- 5. Все стандартные изделия
SELECT * FROM v_where_used
WHERE "Раздел" = 'Стандартные изделия'
ORDER BY "Наименование";


-- 6. Сводная статистика по базе
SELECT * FROM v_stats;


-- 7. Детали, которые используются в 3+ сборках (универсальные)
SELECT "Обозначение", "Наименование", COUNT(DISTINCT "Родитель") AS "Кол-во_сборок"
FROM v_where_used
WHERE "Обозначение" != ''
GROUP BY "Обозначение", "Наименование"
HAVING COUNT(DISTINCT "Родитель") >= 3
ORDER BY "Кол-во_сборок" DESC;


-- 8. Все сборки, где встречается материал "Сталь"
SELECT DISTINCT "Родитель"
FROM v_where_used
WHERE "Раздел" = 'Материалы'
  AND "Наименование" LIKE '%Сталь%';


-- 9. Спецификации, обновлённые за последние сутки
SELECT * FROM sync_log
WHERE julianday(synced_at) >= julianday('now', 'localtime', '-1 day')
ORDER BY synced_at DESC;


-- 10. Ошибки при обновлении
SELECT * FROM sync_log
WHERE status LIKE 'error%'
ORDER BY synced_at DESC;


-- 11. Недавно появившиеся/изменённые позиции
SELECT * FROM v_usage_with_time ORDER BY updated_at DESC LIMIT 100;


-- 12. История удалённых позиций
SELECT id, datetime(__updated_ms/1000,'unixepoch','localtime') AS removed_at
FROM _chronicle_usage WHERE __deleted = 1 ORDER BY __updated_ms DESC;


-- 13. Иерархия для детали: от детали до заказа
SELECT * FROM v_part_hierarchy
WHERE "Обозначение" = 'ПНЕВМО.700000.000-228';