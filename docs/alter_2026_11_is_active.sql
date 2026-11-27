/* =====================================================================
   ALTER 2026-11 · is_active tự động + bỏ reason_code
   Người quản trị DB chạy 1 lần trên DB đang chạy (DB mới: chỉ cần docs/schema_nvl.sql, đã gồm thay đổi này).
   Chạy được nhiều lần (IF EXISTS / IF NOT EXISTS). Cả file trong 1 transaction: lỗi thì không đổi gì.

     1. Bỏ nvl.fact_stock_movement.reason_code (chưa từng được ghi).
     2. Thêm last_seen_date cho dim_warehouse, dim_material, dim_product.
     3. Điền last_seen_date cho mã đã có, từ dữ liệu thô nvl_raw (cùng cột mà clean/masters dùng).
   is_active được pipeline tự tính lại ở lần chạy kế tiếp (bước "trạng thái hoạt động danh mục").
   ===================================================================== */
BEGIN;

ALTER TABLE nvl.fact_stock_movement DROP COLUMN IF EXISTS reason_code;

ALTER TABLE nvl.dim_warehouse ADD COLUMN IF NOT EXISTS last_seen_date date;
ALTER TABLE nvl.dim_material  ADD COLUMN IF NOT EXISTS last_seen_date date;
ALTER TABLE nvl.dim_product   ADD COLUMN IF NOT EXISTS last_seen_date date;

COMMENT ON COLUMN nvl.dim_warehouse.last_seen_date IS 'ngày dữ liệu của file gần nhất có mã này';
COMMENT ON COLUMN nvl.dim_material.last_seen_date  IS 'ngày dữ liệu của file gần nhất có mã này';
COMMENT ON COLUMN nvl.dim_product.last_seen_date   IS 'ngày dữ liệu của file gần nhất có mã này';

-- ngày dữ liệu của mỗi file đã xử lý: cuối kỳ, file không có kỳ (công thức) = ngày nạp
CREATE TEMP TABLE _b ON COMMIT DROP AS
SELECT id, coalesce(to_date, created_at::date) AS d FROM nvl_raw.load_batch WHERE status = 'processed';

-- kho
WITH seen AS (
    SELECT btrim(code) AS code, max(_b.d) AS d
    FROM (
        SELECT batch_id, to_wh_code AS code FROM nvl_raw.purchase_detail
        UNION ALL SELECT batch_id, to_wh_code   FROM nvl_raw.receipt_detail
        UNION ALL SELECT batch_id, from_wh_code FROM nvl_raw.receipt_detail
        UNION ALL SELECT batch_id, from_wh_code FROM nvl_raw.issue_detail
        UNION ALL SELECT batch_id, to_wh_code   FROM nvl_raw.issue_detail
        UNION ALL SELECT batch_id, wh_code      FROM nvl_raw.stock_summary
        UNION ALL SELECT batch_id, wh_code      FROM nvl_raw.stock_ledger_detail
        UNION ALL SELECT batch_id, wh_code      FROM nvl_raw.processing_cost
        UNION ALL SELECT r.batch_id, u.c FROM nvl_raw.recipe r, unnest(string_to_array(r.wh_codes, ',')) AS u(c)
    ) x JOIN _b ON _b.id = x.batch_id
    WHERE code IS NOT NULL
    GROUP BY 1
)
UPDATE nvl.dim_warehouse w SET last_seen_date = greatest(w.last_seen_date, s.d)
FROM seen s WHERE s.code = w.code;

-- NVL / hàng hoá
WITH seen AS (
    SELECT btrim(code) AS code, max(_b.d) AS d
    FROM (
        SELECT batch_id, item_code AS code FROM nvl_raw.purchase_detail
        UNION ALL SELECT batch_id, item_code     FROM nvl_raw.receipt_detail
        UNION ALL SELECT batch_id, item_code     FROM nvl_raw.issue_detail
        UNION ALL SELECT batch_id, item_code     FROM nvl_raw.stock_summary
        UNION ALL SELECT batch_id, item_code     FROM nvl_raw.stock_ledger_detail
        UNION ALL SELECT batch_id, material_code FROM nvl_raw.recipe
    ) x JOIN _b ON _b.id = x.batch_id
    WHERE code IS NOT NULL
    GROUP BY 1
)
UPDATE nvl.dim_material m SET last_seen_date = greatest(m.last_seen_date, s.d)
FROM seen s WHERE s.code = m.code;

-- món
WITH seen AS (
    SELECT btrim(code) AS code, max(_b.d) AS d
    FROM (
        SELECT batch_id, product_code AS code FROM nvl_raw.issue_detail
        UNION ALL SELECT batch_id, product_code FROM nvl_raw.recipe
        UNION ALL SELECT batch_id, product_code FROM nvl_raw.processing_cost
    ) x JOIN _b ON _b.id = x.batch_id
    WHERE code IS NOT NULL
    GROUP BY 1
)
UPDATE nvl.dim_product p SET last_seen_date = greatest(p.last_seen_date, s.d)
FROM seen s WHERE s.code = p.code;

COMMIT;

-- Kiểm tra sau khi chạy: số mã chưa có last_seen_date (nên là 0 hoặc rất ít)
-- SELECT 'kho' t, count(*) FILTER (WHERE last_seen_date IS NULL) FROM nvl.dim_warehouse
-- UNION ALL SELECT 'nvl', count(*) FILTER (WHERE last_seen_date IS NULL) FROM nvl.dim_material
-- UNION ALL SELECT 'món', count(*) FILTER (WHERE last_seen_date IS NULL) FROM nvl.dim_product;
