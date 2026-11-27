/* =====================================================================
   HỆ THỐNG KHO NVL – NYNA COFFEE  · schema đầy đủ nvl_raw + nvl (bản hiện hành, gồm alter_2026_11_is_active)
   Người quản trị DB chạy file này khi tạo DB MỚI. DB đang chạy: chạy các file docs/alter_*.sql theo thứ tự.
   Pipeline không chạy file này và không tạo / sửa bảng.
     nvl_raw : dữ liệu thô từ file Excel iPOS + nhật ký nạp (ghi bởi package load_raw)
     nvl     : dữ liệu đã làm sạch (load_nvl) + kết quả tính toán (transform). Power BI chỉ đọc schema này.
   Tên schema có tiền tố nvl để không trùng với schema dwh của FABi trong cùng database.
   Mọi logic làm sạch, quy đổi, giá vốn, trừ NVL nằm ở Python (package nvl_pipeline).
   GIÁ VỐN / TIỀN VỐN trong nvl đều do hệ thống tính (COST_METHOD trong .env = 'SYSTEM_WAVG').
   Giá vốn & tiền vốn của iPOS KHÔNG đưa vào nvl – chỉ nằm ở nvl_raw (cột ivt_*, *_amount);
   mọi dòng fact có batch_id + sheet_name + row_no để truy về dòng nvl_raw khi sau này chuyển sang dùng giá iPOS.
   SQL ở đây chỉ gồm bảng (8 bảng nvl_raw + 17 bảng nvl). View cho Power BI làm ở migration sau.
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
                  CHECK (report_code IN ('A11_PURCHASE','A05_RECEIPT','A03_ISSUE','XNT_DETAIL','A06_STOCK','BOM','PROCESSING_COST')),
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

-- A06 Báo cáo xuất nhập tồn tổng hợp (dự phòng khi không có bản chi tiết)
CREATE TABLE IF NOT EXISTS nvl_raw.stock_summary (
    batch_id bigint NOT NULL REFERENCES nvl_raw.load_batch (id) ON DELETE CASCADE,
    sheet_name text, row_no integer,
    item_code text, item_name text, item_group_code text, item_group_name text,
    wh_code text, wh_name text, uom_code text, uom_name text,
    open_qty text, open_amount text, in_qty text, in_amount text,
    out_qty text, out_amount text, close_qty text, close_amount text
);
CREATE INDEX IF NOT EXISTS ix_stock_summary_batch ON nvl_raw.stock_summary (batch_id);

-- XNT CHI TIẾT: như A06 nhưng tách SL nhập/xuất theo từng loại (gồm điều chỉnh kiểm kê).
-- Nguồn chính cho tồn kỳ; ưu tiên hơn A06 khi cùng kỳ × kho.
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

-- Processing cost iPOS: chỉ lưu tham chiếu, không dùng tính giá
CREATE TABLE IF NOT EXISTS nvl_raw.processing_cost (
    batch_id bigint NOT NULL REFERENCES nvl_raw.load_batch (id) ON DELETE CASCADE,
    sheet_name text, row_no integer,
    product_code text, product_name text, uom_code text, uom_name text,
    wh_code text, wh_name text, qty text,
    material_total text,     -- Tổng giá vốn NVL
    amount text,             -- Giá vốn
    unit_price text,         -- Đơn giá bán
    ratio text               -- Tỷ lệ giá vốn
);
CREATE INDEX IF NOT EXISTS ix_processing_cost_batch ON nvl_raw.processing_cost (batch_id);

/* =====================================================================
   NVL – danh mục
   Không có cột nhập tay: mọi giá trị do Python suy ra từ Excel iPOS và dwh FABi.
   ===================================================================== */
CREATE TABLE IF NOT EXISTS nvl.dim_warehouse (
    code             text PRIMARY KEY,     -- bảng khác: warehouse_code
    name             text,
    type             text CHECK (type IN ('central','store')),  -- central (tên 'KHO TỔNG…') | store | NULL = chỉ thấy mã trong công thức
    fabi_store_id    text,                 -- dwh.dim_store.pos_id – Python tự ghép (kho tổng để trống)
    fabi_store_name  text,
    store_map_method text CHECK (store_map_method IN ('NAME','BILL')),  -- NULL = chưa ghép
    is_active        boolean NOT NULL DEFAULT true,          -- false = không có trong file nào suốt INACTIVE_AFTER_MONTHS tháng
    last_seen_date   date,                                   -- ngày dữ liệu của file gần nhất có mã này
    updated_at       timestamptz NOT NULL DEFAULT now()      -- lần cuối dữ liệu của dòng thực sự đổi
);

CREATE TABLE IF NOT EXISTS nvl.dim_uom (
    code       text PRIMARY KEY,           -- bảng khác: uom_code
    name       text,
    dimension  text CHECK (dimension IN ('mass','volume','count')),
    si_factor  numeric                     -- KG=1000, GR=1, LIT=1000, ML=1
);

CREATE TABLE IF NOT EXISTS nvl.dim_material (
    code              text PRIMARY KEY,    -- bảng khác: material_code
    name              text,
    item_group_code   text,                -- mã nhóm hàng iPOS (phần lớn trống)
    item_group_name   text,
    base_uom_code     text,                -- đơn vị tính chính
    class             text CHECK (class IN ('EXPENSE','SEMI','RESALE','PACKAGING','INGREDIENT','SUPPLY')),
    is_stock_item     boolean NOT NULL DEFAULT true,   -- false: khoản chi phí (phí ship…)
    is_semi_finished  boolean NOT NULL DEFAULT false,
    is_active         boolean NOT NULL DEFAULT true,     -- false = không có trong file nào suốt INACTIVE_AFTER_MONTHS tháng
    last_seen_date    date,                              -- ngày dữ liệu của file gần nhất có mã này
    updated_at        timestamptz NOT NULL DEFAULT now() -- lần cuối dữ liệu của dòng thực sự đổi
);

-- (trước: material_uom_conversion) 1 đơn vị chính = qty_per_base đơn vị uom_code (vd Sữa đặc: 1 HOP = 913 ML)
CREATE TABLE IF NOT EXISTS nvl.unit_conversion (
    material_code text NOT NULL,
    uom_code      text NOT NULL,
    qty_per_base  numeric NOT NULL CHECK (qty_per_base > 0),
    source        text NOT NULL CHECK (source IN ('identity','standard','observed','name')),
    sample_count  integer,
    min_ratio     numeric,
    max_ratio     numeric,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (material_code, uom_code)
);

CREATE TABLE IF NOT EXISTS nvl.dim_supplier (
    code        text PRIMARY KEY,          -- bảng khác: supplier_code
    name        text,
    tax_code    text,
    is_retail   boolean NOT NULL DEFAULT false,  -- NCC lẻ / chợ / siêu thị
    updated_at  timestamptz NOT NULL DEFAULT now()   -- lần cuối dữ liệu của dòng thực sự đổi
);

CREATE TABLE IF NOT EXISTS nvl.dim_product (
    code                  text PRIMARY KEY,    -- mã món iPOS (ITEM-xxxx); bảng khác: product_code
    name                  text,
    uom_code              text,
    fabi_item_id          text,                -- = code (FABi và iPOS dùng chung mã ITEM-xxxx)
    resale_material_code  text,                -- món chính là hàng hoá trong kho → trừ 1:1
    is_active             boolean NOT NULL DEFAULT true,     -- false = không có trong file nào suốt INACTIVE_AFTER_MONTHS tháng
    last_seen_date        date,                              -- ngày dữ liệu của file gần nhất có mã này
    updated_at            timestamptz NOT NULL DEFAULT now() -- lần cuối dữ liệu của dòng thực sự đổi
);

CREATE TABLE IF NOT EXISTS nvl.dim_doc_type (
    name            text PRIMARY KEY,          -- bảng khác: doc_type_name
    direction       smallint NOT NULL CHECK (direction IN (1,-1)),  -- +1 nhập / -1 xuất
    movement_class  text NOT NULL,
    is_internal     boolean NOT NULL DEFAULT false
);
-- Đủ các loại nhập/xuất của XNT chi tiết. Python so khớp tên đã chuẩn hoá (huỷ = hủy, không phân biệt hoa thường).
INSERT INTO nvl.dim_doc_type (name, direction, movement_class, is_internal) VALUES
  ('Nhập mua hàng',     1, 'PURCHASE',       false),
  ('Nhập điều chỉnh',   1, 'COUNT_ADJ_IN',   false),   -- kiểm kê: dư
  ('Nhập điều chuyển',  1, 'TRANSFER_IN',    true),
  ('Nhập chế biến',     1, 'PROCESS_IN',     false),
  ('Nhập trả lại',      1, 'RETURN_IN',      false),
  ('Nhập sơ chế',       1, 'PREP_IN',        false),
  ('Nhập khác',         1, 'OTHER_IN',       false),
  ('Nhập thu hồi',      1, 'RECALL_IN',      false),
  ('Xuất bán hàng',    -1, 'SALE_OTHER',     false),
  ('Xuất điều chỉnh',  -1, 'COUNT_ADJ_OUT',  false),   -- kiểm kê: hụt
  ('Xuất điều chuyển', -1, 'TRANSFER_OUT',   true),
  ('Xuất hủy',         -1, 'WASTE',          false),
  ('Xuất chế biến',    -1, 'PROCESS_OUT',    false),
  ('Xuất bán POS',     -1, 'SALE_POS',       false),
  ('Xuất trả lại',     -1, 'RETURN',         false),
  ('Xuất sơ chế',      -1, 'PREP_OUT',       false),
  ('Xuất khác',        -1, 'OTHER_OUT',      false)
ON CONFLICT DO NOTHING;

/* =====================================================================
   NVL – công thức (BOM)
   ===================================================================== */
CREATE TABLE IF NOT EXISTS nvl.bom_header (
    recipe_code       text PRIMARY KEY,
    product_code      text NOT NULL,
    product_uom_code  text,
    effective_from    date NOT NULL,          -- Ngày áp dụng
    status            text,                   -- Đang hoạt động | Không hoạt động
    channel_code      text,
    applies_all_warehouses boolean NOT NULL,  -- true khi "Mã kho áp dụng" trống
    warehouse_codes   text[],                 -- NULL = mọi kho
    created_at        timestamp, created_by text,
    updated_at        timestamp, updated_by text,
    last_batch_id     bigint
);

-- Định lượng theo PHIÊN BẢN: iPOS sửa định lượng tại chỗ, Python băm nội dung mỗi lần nạp, khác thì mở phiên bản mới.
CREATE TABLE IF NOT EXISTS nvl.bom_line (
    recipe_code   text NOT NULL,
    version_no    integer NOT NULL,           -- 1, 2, … tăng khi nội dung công thức đổi
    valid_from_ts timestamp NOT NULL,         -- bản đầu 1900-01-01; bản sau = "Ngày cập nhật" iPOS
    valid_to_ts   timestamp,                  -- NULL = phiên bản hiện hành
    content_hash  text NOT NULL,              -- MD5 nội dung (NVL|ĐVT|định lượng) của cả phiên bản
    batch_id      bigint,                     -- lô nạp phát hiện phiên bản
    seq           integer NOT NULL,           -- (trước: line_no)
    material_code text NOT NULL,
    uom_code      text NOT NULL,              -- đơn vị trong công thức
    qty           numeric NOT NULL,           -- định lượng / 1 đơn vị món
    qty_per_base  numeric,
    qty_base      numeric,                    -- định lượng theo đơn vị chính (NULL = thiếu quy đổi)
    PRIMARY KEY (recipe_code, version_no, seq),
    CHECK (valid_to_ts IS NULL OR valid_to_ts > valid_from_ts)
);

-- món × kho × khoảng ngày → 1 công thức. to_date NULL = đang dùng. Python dựng lại mỗi lần build.
CREATE TABLE IF NOT EXISTS nvl.bom_validity (
    product_code    text NOT NULL,
    warehouse_code  text NOT NULL,
    from_date       date NOT NULL,
    to_date         date,
    recipe_code     text NOT NULL,
    PRIMARY KEY (product_code, warehouse_code, from_date),
    CHECK (to_date IS NULL OR to_date >= from_date)
);

/* =====================================================================
   NVL – fact
   ===================================================================== */

-- Biến động kho: 1 dòng chứng từ nhập (A05) / xuất (A03)
CREATE TABLE IF NOT EXISTS nvl.fact_stock_movement (
    batch_id                bigint NOT NULL,
    source_report           text   NOT NULL CHECK (source_report IN ('A05','A03')),
    doc_code                text   NOT NULL,
    doc_type_name           text   NOT NULL,
    class                   text   NOT NULL,      -- (trước: movement_class) = dim_doc_type.movement_class
    direction               smallint NOT NULL CHECK (direction IN (1,-1)),
    doc_datetime            timestamp NOT NULL,
    doc_date                date   NOT NULL,
    ref_doc_code            text,
    method                  text,
    status                  text,
    doc_note                text,
    warehouse_code          text   NOT NULL,      -- kho bị thay đổi tồn
    counter_warehouse_code  text,
    supplier_code           text,
    customer_code           text,
    product_code            text,                 -- chỉ có ở Xuất bán POS
    product_qty             numeric,
    material_code           text   NOT NULL,
    seq                     integer NOT NULL,     -- thứ tự trong (doc, product, material)
    item_note               text,
    doc_uom_code            text,
    doc_qty                 numeric,
    base_qty                numeric NOT NULL,     -- luôn dương, đơn vị chính
    signed_base_qty         numeric NOT NULL,     -- + nhập / - xuất
    unit_cost               numeric,              -- = fact_valuation.avg_unit_cost
    cost_amount             numeric,              -- base_qty × unit_cost (luôn dương)
    signed_cost_amount      numeric,
    cost_method             text,                 -- SYSTEM_WAVG
    sheet_name              text,                 -- truy về nvl_raw.receipt_detail / issue_detail
    row_no                  integer
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_mov_line
    ON nvl.fact_stock_movement (source_report, doc_code, coalesce(product_code, ''), material_code, seq);
CREATE INDEX IF NOT EXISTS ix_mov_date_wh  ON nvl.fact_stock_movement (doc_date, warehouse_code);
CREATE INDEX IF NOT EXISTS ix_mov_material ON nvl.fact_stock_movement (material_code, doc_date);

-- Mua hàng (A11) + chỉ số giá do Python tính
CREATE TABLE IF NOT EXISTS nvl.fact_purchase_line (
    batch_id               bigint NOT NULL,
    doc_code               text NOT NULL,
    doc_datetime           timestamp NOT NULL,
    doc_date               date NOT NULL,
    ref_code               text,
    doc_note               text,
    warehouse_code         text NOT NULL,
    supplier_code          text,
    material_code          text NOT NULL,
    seq                    integer NOT NULL,  -- (trước: line_seq)
    item_note              text,
    doc_uom_code           text,
    doc_qty                numeric,
    doc_unit_price         numeric,
    base_qty               numeric NOT NULL,
    base_unit_price        numeric,
    amount_before_discount numeric,
    discount_amount        numeric,
    amount_after_discount  numeric,
    vat_amount             numeric,
    total_amount           numeric,
    unit_cost_excl_vat     numeric,          -- GIÁ MUA (không phải giá vốn) = amount_after_discount / base_qty
    unit_cost_incl_vat     numeric,          -- giá mua gồm VAT = total_amount / base_qty
    prev_unit_cost         numeric,          -- giá lần mua trước (toàn chuỗi)
    month_avg_unit_cost    numeric,          -- giá mua BQ chuỗi trong tháng
    pct_vs_prev            numeric,
    pct_vs_month_avg       numeric,
    is_zero_price          boolean,
    main_supplier_code     text,             -- NCC có tổng tiền mua lớn nhất (toàn bộ dữ liệu đã nạp)
    is_main_supplier       boolean,
    sheet_name             text,             -- truy về nvl_raw.purchase_detail
    row_no                 integer,
    PRIMARY KEY (doc_code, material_code, seq)
);
CREATE INDEX IF NOT EXISTS ix_pur_date_wh  ON nvl.fact_purchase_line (doc_date, warehouse_code);
CREATE INDEX IF NOT EXISTS ix_pur_material ON nvl.fact_purchase_line (material_code, doc_date);

-- Tồn kỳ + tiêu hao thực tế theo KỲ KIỂM KÊ (kỳ của file XNT): 1 kỳ × 1 kho × 1 NVL.
--   actual_usage_qty = open + in_qty_ex_adjust − out_qty_ex_usage − close
--   variance_qty     = actual_usage_qty − std_usage_qty
-- Kỳ của cùng một kho KHÔNG được chồng nhau (vd 01–23/11 và 01–30/11): khi nạp kỳ mới,
--   nvl_writer phải xoá các kỳ chồng lấn của kho đó trước; ràng buộc EXCLUDE bên dưới chặn nếu quên.
-- Giá vốn: kỳ vắt qua 2 tháng thì dùng giá tháng chứa to_date.
CREATE TABLE IF NOT EXISTS nvl.fact_stock_period (
    from_date         date NOT NULL,          -- (trước: period_from)
    to_date           date NOT NULL,          -- (trước: period_to)
    warehouse_code    text NOT NULL,
    material_code     text NOT NULL,
    source_report     text NOT NULL CHECK (source_report IN ('XNT_DETAIL','A06','NONE')),
    uom_code          text,
    open_qty          numeric,
    purchase_qty      numeric, adjust_in_qty  numeric, transfer_in_qty  numeric, process_in_qty numeric,
    return_in_qty     numeric, prep_in_qty    numeric, other_in_qty     numeric, recall_in_qty  numeric,
    in_qty            numeric,
    sale_other_qty    numeric, adjust_out_qty numeric, transfer_out_qty numeric, waste_qty      numeric,
    process_out_qty   numeric, sale_pos_qty   numeric, return_out_qty   numeric, prep_out_qty   numeric,
    other_out_qty     numeric,
    out_qty           numeric,
    close_qty         numeric,
    batch_id          bigint,
    adjust_source      text CHECK (adjust_source IN ('FILE','DERIVED','NONE')),
    in_qty_ex_adjust   numeric,
    out_qty_ex_usage   numeric,
    count_adjust_qty   numeric,               -- dư (+) / hụt (−) kiểm kê
    actual_usage_qty   numeric,
    std_usage_qty      numeric,
    variance_qty       numeric,               -- + = dùng nhiều hơn định mức
    unit_cost          numeric,               -- = fact_valuation.avg_unit_cost của tháng chứa to_date
    open_value         numeric,
    close_value        numeric,
    waste_value        numeric,
    actual_usage_value numeric,
    std_usage_value    numeric,
    variance_value     numeric,
    count_adjust_value numeric,
    cost_method        text,
    PRIMARY KEY (from_date, to_date, warehouse_code, material_code),
    CHECK (from_date <= to_date),
    CONSTRAINT ex_stock_period_overlap EXCLUDE USING gist (
        warehouse_code WITH =,
        material_code  WITH =,
        daterange(from_date, to_date, '[]') WITH &&
    )
);

-- (trước: fact_material_cost) BẢNG GIÁ GỐC: giá vốn BQ gia quyền tháng (toàn chuỗi).
-- Giá tồn đầu kỳ: BQ tháng trước → mua trong tháng → lần mua gần nhất TRƯỚC kỳ
--   → lần mua đầu tiên SAU kỳ → cộng giá NVL theo công thức → NO_PRICE
CREATE TABLE IF NOT EXISTS nvl.fact_valuation (
    month                   date NOT NULL CHECK (month = date_trunc('month', month)::date),  -- (trước: cost_month) ngày 1 của tháng
    material_code           text NOT NULL,
    open_qty                numeric NOT NULL,
    open_value              numeric NOT NULL,
    purchase_qty            numeric NOT NULL,
    purchase_value          numeric NOT NULL,
    avg_unit_cost           numeric,
    last_purchase_unit_cost numeric,
    close_qty               numeric,
    close_value             numeric,
    open_price_source       text CHECK (open_price_source IN ('PREV_MONTH','MONTH_PURCHASE','LAST_PURCHASE','NEXT_PURCHASE','BOM_ROLLUP')),
    cost_source             text NOT NULL CHECK (cost_source IN ('WAVG','CARRY_FORWARD','LAST_PURCHASE','NEXT_PURCHASE','BOM_ROLLUP','NO_PRICE')),
    cost_method             text NOT NULL,      -- SYSTEM_WAVG
    PRIMARY KEY (month, material_code)
);

-- Tiêu hao định mức: 1 dòng bán FABi × 1 NVL
CREATE TABLE IF NOT EXISTS nvl.fact_theoretical_usage (
    sale_date       date NOT NULL,
    sale_datetime   timestamp,
    warehouse_code  text,
    fabi_sale_key   text NOT NULL,          -- khoá dòng bán FABi = (fabi_sale_key, fabi_item_id, item_seq)
    item_seq        integer NOT NULL,
    product_code    text,
    fabi_item_id    text,
    sold_qty        numeric NOT NULL,
    is_gift         boolean,
    recipe_code     text,
    seq             integer NOT NULL,       -- thứ tự NVL trong 1 dòng bán (bung bán thành phẩm có thể lặp NVL)
    bom_level       smallint,
    material_code   text,
    base_qty        numeric,
    status          text NOT NULL           -- (trước: usage_status)
                    CHECK (status IN ('OK','RESALE_1_1','NO_BOM','NO_UOM_CONV','NO_WAREHOUSE','NO_PRODUCT')),
    unit_cost       numeric,                -- = fact_valuation.avg_unit_cost
    cost_amount     numeric,
    cost_method     text,
    PRIMARY KEY (fabi_sale_key, fabi_item_id, item_seq, seq)
);
CREATE INDEX IF NOT EXISTS ix_tu_date_wh ON nvl.fact_theoretical_usage (sale_date, warehouse_code);
CREATE INDEX IF NOT EXISTS ix_tu_material ON nvl.fact_theoretical_usage (material_code, sale_date);

-- Khớp điều chuyển XNB ↔ NNB theo phiếu × NVL
CREATE TABLE IF NOT EXISTS nvl.fact_transfer (
    out_doc_code      text NOT NULL,
    in_doc_code       text,
    from_warehouse_code text,
    to_warehouse_code   text,
    material_code     text NOT NULL,
    out_datetime      timestamp,
    in_datetime       timestamp,
    out_date          date,
    lag_hours         numeric,
    out_qty           numeric,
    in_qty            numeric,
    diff_qty          numeric,
    out_status        text,
    match_status      text CHECK (match_status IN ('MATCHED','PENDING','QTY_MISMATCH')),
    unit_cost         numeric,
    out_value         numeric,
    diff_value        numeric,
    PRIMARY KEY (out_doc_code, material_code)
);

-- Tồn theo ngày × kho × NVL
CREATE TABLE IF NOT EXISTS nvl.fact_stock_daily (
    date              date NOT NULL,        -- (trước: stock_date)
    warehouse_code    text NOT NULL,
    material_code     text NOT NULL,
    open_qty          numeric NOT NULL,
    purchase_qty      numeric NOT NULL,
    transfer_in_qty   numeric NOT NULL,
    other_in_qty      numeric NOT NULL,     -- nhập khác + trả lại + thu hồi
    sale_pos_qty      numeric NOT NULL,
    waste_qty         numeric NOT NULL,
    transfer_out_qty  numeric NOT NULL,
    other_out_qty     numeric NOT NULL,     -- xuất khác + trả lại + xuất bán hàng
    adjust_in_qty     numeric NOT NULL,
    adjust_out_qty    numeric NOT NULL,
    process_in_qty    numeric NOT NULL,     -- nhập chế biến + sơ chế
    process_out_qty   numeric NOT NULL,     -- xuất chế biến + sơ chế
    close_qty         numeric NOT NULL,
    std_usage_qty     numeric NOT NULL,
    unit_cost         numeric,
    open_value        numeric,
    close_value       numeric,
    waste_value       numeric,
    cost_method       text,
    PRIMARY KEY (date, warehouse_code, material_code)
);
CREATE INDEX IF NOT EXISTS ix_daily_material ON nvl.fact_stock_daily (material_code, date);