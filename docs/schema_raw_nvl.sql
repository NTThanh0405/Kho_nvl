/* =====================================================================
   HỆ THỐNG KHO NVL – NYNA COFFEE  · schema đầy đủ nvl_raw + nvl
   (bản hiện hành, đã gồm alter_2026_11_is_active và alter_2026_11_drop_unused)
   Người quản trị DB chạy file này khi tạo DB MỚI. DB đang chạy: chạy các file docs/alter_*.sql theo thứ tự.
   Pipeline không chạy file này và không tạo / sửa bảng.
     nvl_raw : dữ liệu thô từ file Excel iPOS + nhật ký nạp (ghi bởi package load_raw)
     nvl     : dữ liệu đã làm sạch (load_nvl) + kết quả tính toán (transform). Power BI chỉ đọc schema này.
   Tên schema có tiền tố nvl để không trùng với schema dwh của FABi trong cùng database.
   Mọi logic làm sạch, quy đổi, giá vốn, trừ NVL nằm ở Python (package nvl_pipeline).
   GIÁ VỐN / TIỀN VỐN trong nvl đều do hệ thống tính (COST_METHOD trong .env = 'SYSTEM_WAVG').
   Giá vốn & tiền vốn của iPOS KHÔNG đưa vào nvl – chỉ nằm ở nvl_raw (cột ivt_*, *_amount);
   mọi dòng fact có batch_id + sheet_name + row_no để truy về dòng nvl_raw khi sau này chuyển sang dùng giá iPOS.
   Đầu vào: 5 file Excel iPOS
     A11_PURCHASE → nvl_raw.purchase_detail      (Báo cáo chi tiết mua hàng)
     A05_RECEIPT  → nvl_raw.receipt_detail       (Báo cáo chi tiết nhập kho)
     A03_ISSUE    → nvl_raw.issue_detail         (Báo cáo chi tiết xuất kho)
     A06_STOCK    → nvl_raw.stock_ledger_detail  (Báo cáo xuất nhập tồn chi tiết, gồm điều chỉnh kiểm kê)
     BOM          → nvl_raw.recipe               (Danh sách công thức chế biến)
   SQL ở đây chỉ gồm bảng (6 bảng nvl_raw = load_batch + 5 bảng thô; 17 bảng nvl). View cho Power BI làm ở migration sau.
   Khoá của danh mục = mã gốc iPOS (text) để Python ghi/đọc thẳng, không cần map id.
   Bán hàng đọc từ FABi DWH (schema dwh, cùng database) qua nvl_pipeline/extract/fabi_dwh.py.
   ===================================================================== */

CREATE SCHEMA IF NOT EXISTS nvl_raw;
CREATE SCHEMA IF NOT EXISTS nvl;
-- Cần cho ràng buộc chống chồng kỳ ở nvl.fact_stock_period (extension trusted, chủ database tạo được)
CREATE EXTENSION IF NOT EXISTS btree_gist;

/* =====================================================================
   NVL_RAW
   ===================================================================== */

-- Nhật ký nạp: 1 dòng = 1 file Excel
CREATE TABLE IF NOT EXISTS nvl_raw.load_batch (
    id            bigserial PRIMARY KEY,           -- bảng khác gọi là batch_id
    report_code   text NOT NULL
                  CHECK (report_code IN ('A11_PURCHASE','A05_RECEIPT','A03_ISSUE','A06_STOCK','BOM')),
    file_name     text NOT NULL,        -- tên file lúc bỏ vào inbox
    archive_path  text,                 -- đường dẫn trong data/archive (đã đổi tên / thêm hậu tố) để mở lại file gốc
    file_sha256   text NOT NULL,        -- phát hiện nạp trùng file
    from_date     date,                 -- kỳ báo cáo đọc trong file
    to_date       date,
    warehouse_codes text[],             -- các kho có trong file (phạm vi xoá – nạp lại); NULL = không theo kho (công thức)
    row_count     integer,
    status        text NOT NULL DEFAULT 'loaded'
                  CHECK (status IN ('loaded','processed','failed','superseded')),
    message       text,
    created_at    timestamptz NOT NULL DEFAULT now(),  -- thời điểm nạp
    processed_at  timestamptz,
    CHECK (from_date IS NULL OR to_date IS NULL OR from_date <= to_date)
);
CREATE INDEX IF NOT EXISTS ix_load_batch_sha256 ON nvl_raw.load_batch (file_sha256);

-- Các bảng thô: mọi cột text, đúng thứ tự cột trong Excel. batch_id + sheet_name + row_no để truy về file gốc.

-- A11 Báo cáo chi tiết mua hàng
CREATE TABLE IF NOT EXISTS nvl_raw.purchase_detail (
    batch_id bigint NOT NULL REFERENCES nvl_raw.load_batch (id) ON DELETE CASCADE,
    sheet_name text, row_no integer,
    doc_code text, doc_type text, doc_datetime text, ref_code text, doc_note text,
    from_wh_code text, from_wh_name text, to_wh_code text, to_wh_name text,
    supplier_code text, supplier_name text, supplier_tax_code text,
    item_code text, item_name text, item_note text, item_group_code text, item_group_name text,
    doc_uom_code text, doc_uom_name text, doc_qty text, doc_unit_price text,
    base_uom_code text, base_uom_name text, base_qty text, base_unit_price text,
    amount_before_discount text, discount_amount text, amount_after_discount text,
    vat_amount text, total_amount text
);
CREATE INDEX IF NOT EXISTS ix_purchase_detail_batch ON nvl_raw.purchase_detail (batch_id);

-- A05 Báo cáo chi tiết nhập kho
CREATE TABLE IF NOT EXISTS nvl_raw.receipt_detail (
    batch_id bigint NOT NULL REFERENCES nvl_raw.load_batch (id) ON DELETE CASCADE,
    sheet_name text, row_no integer,
    doc_code text, doc_type text, doc_datetime text, ref_code text, method text, status text, doc_note text,
    from_wh_code text, from_wh_name text, to_wh_code text, to_wh_name text,
    supplier_code text, supplier_name text, customer_code text, customer_name text,
    item_code text, item_name text, item_note text, item_group_code text, item_group_name text,
    doc_uom_code text, doc_uom_name text, doc_qty text,
    base_uom_code text, base_uom_name text, base_qty text,
    ivt_unit_cost text, ivt_amount text
);
CREATE INDEX IF NOT EXISTS ix_receipt_detail_batch ON nvl_raw.receipt_detail (batch_id);

-- A03 Báo cáo chi tiết xuất kho
CREATE TABLE IF NOT EXISTS nvl_raw.issue_detail (
    batch_id bigint NOT NULL REFERENCES nvl_raw.load_batch (id) ON DELETE CASCADE,
    sheet_name text, row_no integer,
    doc_code text, doc_type text, doc_datetime text, ref_code text, method text, status text, doc_note text,
    from_wh_code text, from_wh_name text, to_wh_code text, to_wh_name text,
    supplier_code text, supplier_name text, customer_code text, customer_name text,
    product_code text, product_name text, product_uom_name text, product_qty text,
    item_code text, item_name text, item_note text, item_group_code text, item_group_name text,
    doc_uom_code text, doc_uom_name text, doc_qty text,
    base_uom_code text, base_uom_name text, base_qty text,
    ivt_unit_cost text, ivt_amount text
);
CREATE INDEX IF NOT EXISTS ix_issue_detail_batch ON nvl_raw.issue_detail (batch_id);

-- A06 Báo cáo xuất nhập tồn chi tiết: SL nhập/xuất tách theo từng loại (gồm điều chỉnh kiểm kê).
-- Nguồn tồn đầu kỳ / cuối kỳ theo kho.
CREATE TABLE IF NOT EXISTS nvl_raw.stock_ledger_detail (
    batch_id bigint NOT NULL REFERENCES nvl_raw.load_batch (id) ON DELETE CASCADE,
    sheet_name text, row_no integer,
    item_code text, item_name text, item_group_code text, item_group_name text,
    wh_code text, wh_name text, uom_code text, uom_name text,
    open_qty text, open_amount text,
    in_purchase text, in_adjust text, in_transfer text, in_process text, in_return text,
    in_preprocess text, in_other text, in_recall text, in_total text, in_amount text,
    out_sale text, out_adjust text, out_transfer text, out_waste text, out_process text,
    out_pos text, out_return text, out_preprocess text, out_other text, out_total text, out_amount text,
    close_qty text, close_amount text
);
CREATE INDEX IF NOT EXISTS ix_stock_ledger_detail_batch ON nvl_raw.stock_ledger_detail (batch_id);

-- Danh sách công thức chế biến
CREATE TABLE IF NOT EXISTS nvl_raw.recipe (
    batch_id bigint NOT NULL REFERENCES nvl_raw.load_batch (id) ON DELETE CASCADE,
    sheet_name text, row_no integer,
    product_code text, product_name text, product_uom_code text,
    material_code text, material_name text, material_uom_code text, qty text,
    effective_date text, wh_codes text, channel_code text, channel_name text,
    code text,               -- mã công thức (giữ đúng vị trí cột trong Excel)
    status text, created_at text, created_by text, updated_at text, updated_by text
);
CREATE INDEX IF NOT EXISTS ix_recipe_batch ON nvl_raw.recipe (batch_id);