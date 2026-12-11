# products-py
Simple Python webservice which expose API for managing products

---

## Features

- **P1: Administration API** — manage categories, manage products, manage product images 
- **P1: Public API** — search products, get product
- **P2: Hot products** — most visited products, reports
- **P2: Tags** — Offering: Additional locical grouping of products
- **P2: Related products** — Offering hints: Add relations between products

---

## High Level Plan

### 1. Project Setup
- environment setup: MariaDB, Redis
- initialize project: Python, Django, API, ORM 

### 2. API definition
- Categogy - CRUD
- Product - CRUD
- Swagger

### 3. Users, RBAG, user session, API authorization
- Create permissions: category_admin, product_admin, product_merchandise,reports_seller, common_user
- Create roles: ADMINISTRATOR, PRODUCT-MANAGER, MERCHANDISER, ANALYST, USER 

### 4. Category and Product data models
- Category: name, parent_category
- Product: sku, title, description, price, category, thumbnail_accessor, created_on, modified_on, created_by, modified_by, version
- Product_image: product_id, image_id, type
- Image: id, name, title, accessor, created_on, created_by

### 5. Images management
- API definition - CRUD, search, upload
- storage - persist image on file system (replacable with S3)
- implementation

### 6. Category and product API implementation
- Category CRUD API implementation
- Product CRUD API imeplementation
- Product search by sku, title (like, case insensitive), categories, from_price, to_price

### 7. Logging and tracing
- Set logging format (ease later integration with monitoring)
- Add tracing - instrument with OpenTelemetry

### 8. Add hot products fuctionality (optional)
- Model for hot products
- Implementation with events
- API for reports

### 9. Add tags functionality (optional)
- Model for Tag: title, active_from, active_to
- Model for Tag_Product: product_id, tag_id, active_from, active_to
- API: CRUD for Tag, Add tag to products, Remove tag from products, Get products by tags

### 10. Add related products functionality (optional)
- model for RELATION: title, priority
- model for PRODUCT_RELATION: relation_id, product_id
- API CRUD for RELATION
- API for get related product for product by relation (relation is optional - group by relations)
### 11. Packaging

