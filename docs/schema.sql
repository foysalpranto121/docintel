BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 0001

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE documents (
    id UUID NOT NULL, 
    original_filename VARCHAR(512) NOT NULL, 
    file_type VARCHAR(16) NOT NULL, 
    mime_type VARCHAR(128) NOT NULL, 
    size_bytes BIGINT NOT NULL, 
    sha256 VARCHAR(64) NOT NULL, 
    storage_path VARCHAR(1024) NOT NULL, 
    status VARCHAR(32) NOT NULL, 
    stage VARCHAR(64), 
    progress INTEGER NOT NULL, 
    attempts INTEGER NOT NULL, 
    page_count INTEGER, 
    ocr_page_count INTEGER, 
    invoice_count INTEGER NOT NULL, 
    error_code VARCHAR(64), 
    error_message TEXT, 
    warnings JSONB, 
    duplicate_of_id UUID, 
    processing_ms INTEGER, 
    uploaded_by VARCHAR(128), 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    started_at TIMESTAMP WITH TIME ZONE, 
    completed_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(duplicate_of_id) REFERENCES documents (id) ON DELETE SET NULL
);

CREATE INDEX ix_documents_created_at ON documents (created_at);

CREATE INDEX ix_documents_file_type ON documents (file_type);

CREATE INDEX ix_documents_sha256 ON documents (sha256);

CREATE INDEX ix_documents_status ON documents (status);

CREATE INDEX ix_documents_status_created ON documents (status, created_at);

CREATE TABLE document_chunks (
    id UUID NOT NULL, 
    document_id UUID NOT NULL, 
    page_number INTEGER NOT NULL, 
    chunk_index INTEGER NOT NULL, 
    content TEXT NOT NULL, 
    embedding_model VARCHAR(128) NOT NULL, 
    embedding VECTOR(384) NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_document_chunks_document_id ON document_chunks (document_id);

CREATE INDEX ix_document_chunks_embedding_model ON document_chunks (embedding_model);

CREATE TABLE document_pages (
    id UUID NOT NULL, 
    document_id UUID NOT NULL, 
    page_number INTEGER NOT NULL, 
    sheet_name VARCHAR(255), 
    method VARCHAR(16) NOT NULL, 
    ocr_confidence FLOAT, 
    char_count INTEGER NOT NULL, 
    text TEXT NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE, 
    CONSTRAINT uq_page_doc_number UNIQUE (document_id, page_number)
);

CREATE INDEX ix_document_pages_document_id ON document_pages (document_id);

CREATE TABLE invoices (
    id UUID NOT NULL, 
    document_id UUID NOT NULL, 
    segment_index INTEGER NOT NULL, 
    page_start INTEGER, 
    page_end INTEGER, 
    source_ref VARCHAR(255), 
    invoice_number VARCHAR(128), 
    invoice_date DATE, 
    supplier_name VARCHAR(512), 
    customer_name VARCHAR(512), 
    subtotal NUMERIC(18, 2), 
    tax NUMERIC(18, 2), 
    total NUMERIC(18, 2), 
    currency VARCHAR(3), 
    field_confidence JSONB NOT NULL, 
    evidence JSONB NOT NULL, 
    extraction_method VARCHAR(32) NOT NULL, 
    extraction_warnings JSONB NOT NULL, 
    raw_extraction JSONB, 
    needs_review BOOLEAN NOT NULL, 
    review_status VARCHAR(16) NOT NULL, 
    is_corrected BOOLEAN NOT NULL, 
    duplicate_key VARCHAR(700), 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_invoices_document_id ON invoices (document_id);

CREATE INDEX ix_invoices_duplicate_key ON invoices (duplicate_key);

CREATE INDEX ix_invoices_invoice_date ON invoices (invoice_date);

CREATE INDEX ix_invoices_invoice_number ON invoices (invoice_number);

CREATE INDEX ix_invoices_needs_review ON invoices (needs_review);

CREATE INDEX ix_invoices_supplier_name ON invoices (supplier_name);

CREATE INDEX ix_invoices_total ON invoices (total);

CREATE TABLE processing_events (
    id UUID NOT NULL, 
    document_id UUID NOT NULL, 
    attempt INTEGER NOT NULL, 
    stage VARCHAR(64) NOT NULL, 
    status VARCHAR(16) NOT NULL, 
    message TEXT, 
    duration_ms INTEGER, 
    details JSONB, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_processing_events_created_at ON processing_events (created_at);

CREATE INDEX ix_processing_events_document_id ON processing_events (document_id);

CREATE TABLE reconciliations (
    id UUID NOT NULL, 
    source_document_id UUID NOT NULL, 
    target_document_id UUID NOT NULL, 
    kind VARCHAR(32) NOT NULL, 
    summary JSONB NOT NULL, 
    results JSONB NOT NULL, 
    created_by VARCHAR(128), 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(source_document_id) REFERENCES documents (id) ON DELETE CASCADE, 
    FOREIGN KEY(target_document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_reconciliations_source_document_id ON reconciliations (source_document_id);

CREATE INDEX ix_reconciliations_target_document_id ON reconciliations (target_document_id);

CREATE TABLE corrections (
    id UUID NOT NULL, 
    invoice_id UUID NOT NULL, 
    field VARCHAR(64) NOT NULL, 
    old_value TEXT, 
    new_value TEXT, 
    corrected_by VARCHAR(128), 
    reason TEXT, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(invoice_id) REFERENCES invoices (id) ON DELETE CASCADE
);

CREATE INDEX ix_corrections_invoice_id ON corrections (invoice_id);

CREATE TABLE line_items (
    id UUID NOT NULL, 
    invoice_id UUID NOT NULL, 
    position INTEGER NOT NULL, 
    description TEXT, 
    quantity NUMERIC(18, 4), 
    unit_price NUMERIC(18, 4), 
    amount NUMERIC(18, 2), 
    PRIMARY KEY (id), 
    FOREIGN KEY(invoice_id) REFERENCES invoices (id) ON DELETE CASCADE
);

CREATE INDEX ix_line_items_invoice_id ON line_items (invoice_id);

CREATE TABLE validation_issues (
    id UUID NOT NULL, 
    document_id UUID NOT NULL, 
    invoice_id UUID, 
    code VARCHAR(64) NOT NULL, 
    severity VARCHAR(16) NOT NULL, 
    field VARCHAR(64), 
    message TEXT NOT NULL, 
    details JSONB, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE, 
    FOREIGN KEY(invoice_id) REFERENCES invoices (id) ON DELETE CASCADE
);

CREATE INDEX ix_validation_issues_code ON validation_issues (code);

CREATE INDEX ix_validation_issues_document_id ON validation_issues (document_id);

CREATE INDEX ix_validation_issues_invoice_id ON validation_issues (invoice_id);

CREATE INDEX IF NOT EXISTS ix_document_pages_fts ON document_pages USING gin (to_tsvector('english', text));

CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding_hnsw ON document_chunks USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS ix_invoices_supplier_trgm_free ON invoices (lower(supplier_name));

INSERT INTO alembic_version (version_num) VALUES ('0001') RETURNING alembic_version.version_num;

COMMIT;

