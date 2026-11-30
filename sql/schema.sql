USE projecthree;

-- 1. Customers
CREATE TABLE customers (
    customer_id CHAR(32) PRIMARY KEY,
    customer_unique_id CHAR(32) NOT NULL,
    customer_zip_code_prefix CHAR(5),
    customer_city VARCHAR(100),
    customer_state CHAR(2)
) ENGINE=InnoDB;

-- 2. Sellers
CREATE TABLE sellers (
    seller_id CHAR(32) PRIMARY KEY,
    seller_zip_code_prefix CHAR(5),
    seller_city VARCHAR(100),
    seller_state CHAR(2)
) ENGINE=InnoDB;

-- 3. Category translations
CREATE TABLE category_translation (
    product_category_name VARCHAR(100) PRIMARY KEY,
    product_category_name_english VARCHAR(100) NOT NULL
) ENGINE=InnoDB;

-- 4. Products
CREATE TABLE products (
    product_id CHAR(32) PRIMARY KEY,
    product_category_name VARCHAR(100),
    product_name_length SMALLINT UNSIGNED,
    product_description_length SMALLINT UNSIGNED,
    product_photos_qty SMALLINT UNSIGNED,
    product_weight_g INT UNSIGNED,
    product_length_cm INT UNSIGNED,
    product_height_cm INT UNSIGNED,
    product_width_cm INT UNSIGNED
) ENGINE=InnoDB;

-- 5. Orders
CREATE TABLE orders (
    order_id CHAR(32) PRIMARY KEY,
    customer_id CHAR(32) NOT NULL,
    order_status VARCHAR(20) NOT NULL,
    order_purchase_timestamp DATETIME,
    order_approved_at DATETIME,
    order_delivered_carrier_date DATETIME,
    order_delivered_customer_date DATETIME,
    order_estimated_delivery_date DATETIME,

    INDEX idx_orders_customer (customer_id),
    INDEX idx_orders_purchase_timestamp (order_purchase_timestamp),
    INDEX idx_orders_status (order_status),

    CONSTRAINT fk_orders_customer
        FOREIGN KEY (customer_id)
        REFERENCES customers(customer_id)
) ENGINE=InnoDB;

-- 6. Order items
CREATE TABLE order_items (
    order_id CHAR(32) NOT NULL,
    order_item_id INT UNSIGNED NOT NULL,
    product_id CHAR(32) NOT NULL,
    seller_id CHAR(32) NOT NULL,
    shipping_limit_date DATETIME,
    price DECIMAL(12,2) NOT NULL,
    freight_value DECIMAL(12,2) NOT NULL,

    PRIMARY KEY (order_id, order_item_id),
    INDEX idx_order_items_product (product_id),
    INDEX idx_order_items_seller (seller_id),

    CONSTRAINT fk_order_items_order
        FOREIGN KEY (order_id)
        REFERENCES orders(order_id),

    CONSTRAINT fk_order_items_product
        FOREIGN KEY (product_id)
        REFERENCES products(product_id),

    CONSTRAINT fk_order_items_seller
        FOREIGN KEY (seller_id)
        REFERENCES sellers(seller_id)
) ENGINE=InnoDB;

-- 7. Order payments
CREATE TABLE order_payments (
    order_id CHAR(32) NOT NULL,
    payment_sequential INT UNSIGNED NOT NULL,
    payment_type VARCHAR(30) NOT NULL,
    payment_installments INT UNSIGNED NOT NULL,
    payment_value DECIMAL(12,2) NOT NULL,

    PRIMARY KEY (order_id, payment_sequential),

    CONSTRAINT fk_order_payments_order
        FOREIGN KEY (order_id)
        REFERENCES orders(order_id)
) ENGINE=InnoDB;

-- 8. Order reviews
CREATE TABLE order_reviews (
    review_id CHAR(32) NOT NULL,
    order_id CHAR(32) NOT NULL,
    review_score TINYINT UNSIGNED,
    review_comment_title TEXT,
    review_comment_message TEXT,
    review_creation_date DATETIME,
    review_answer_timestamp DATETIME,

    PRIMARY KEY (review_id, order_id),
    INDEX idx_order_reviews_order (order_id),

    CONSTRAINT fk_order_reviews_order
        FOREIGN KEY (order_id)
        REFERENCES orders(order_id)
) ENGINE=InnoDB;

-- 9. Geolocation
CREATE TABLE geolocation (
    geolocation_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    geolocation_zip_code_prefix CHAR(5) NOT NULL,
    geolocation_lat DECIMAL(10,7),
    geolocation_lng DECIMAL(10,7),
    geolocation_city VARCHAR(100),
    geolocation_state CHAR(2),

    INDEX idx_geolocation_zip_prefix (geolocation_zip_code_prefix)
) ENGINE=InnoDB;