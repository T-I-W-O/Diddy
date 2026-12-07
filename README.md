# Diddy 🛒
### A Smart E-commerce Platform

Diddy is a full-featured e-commerce platform built with **Django**, designed to deliver a seamless shopping experience for customers while providing powerful administrative tools for managing products, customers, orders, and sales.

It combines a responsive storefront with an administrative dashboard, payment integration, inventory management, automated user management, and business insights.

---

## 🚀 Live Demo

Coming soon.

---

## 🌟 Features

### 🛍️ Customer Experience

- **Interactive Storefront:** Responsive and dynamic interface for product discovery.
- **Authentication System:** User registration, login, and profile management.
- **Smart Cart & Checkout:** Add products to cart, manage items, and complete orders.
- **Order Tracking:** Automatic transaction ID generation for order identification and pickup.
- **User Profiles:** Manage customer information and purchase activity.

### 🧠 Administrative Dashboard

- **Sales Intelligence:** Track best-selling products and top customers.
- **Inventory Control:** Full product management (Add, Edit, Delete).
- **Customer Management:** View registered users and their purchase activity.
- **Admin Notices:** Publish announcements and updates to customers.
- **Order Management:** Monitor and manage customer orders.

### ⚙️ Automated User & Permission Management

Diddy includes an automated Django user and permission management system.

- **Automatic Superuser Creation:** A Django signal automatically creates the initial superuser using credentials supplied through environment variables.
- **Automatic Group Creation:** The system creates two Django groups: `Admin` and `Customer`.
- **Admin Group Assignment:** The automatically created superuser is automatically assigned to the `Admin` group.
- **Role Management:** The groups provide a foundation for managing administrative and customer permissions.

This reduces the need for manual administrator account creation during initial setup.

---

## 📸 Visual Overview

### 🎥 Full System Demo

A complete walkthrough of Diddy is available in `Demo.mp4`.

### Customer Storefront

![Homepage](images/homepage.png)

![Product Description](images/product_description.png)

![Shopping Cart](images/cart.png)

### 🔐 Authentication & User Management

![Login](images/login.png)

![Register](images/register.png)

![Profile](images/profile.png)

### 🧠 Admin Dashboard

![Admin Dashboard](images/dashboard.png)

Additional administrative functionality is demonstrated in the project screenshots and demo video.

---

## 🛠️ Tech Stack

| Technology | Purpose |
|---|---|
| Python | Core programming language |
| Django | Backend framework |
| HTML5, CSS3, JavaScript | Frontend development |
| SQLite | Local development database |
| Supabase PostgreSQL | Production database |
| Cloudinary | Image and media storage |
| Paystack | Payment processing |
| Resend | Email delivery |

---

## ⚙️ Setup & Installation

Follow these steps to run Diddy locally.

### 1. Clone the repository

```bash
git clone https://github.com/T-I-W-O/Diddy.git
cd Diddy
```

### 2. Install dependencies

Make sure Python is installed on your system.

Install the project's dependencies using:

```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

Create a `.env` file in the project's root directory.

Add the following variables:

```env
# =========================
# DJANGO CORE SETTINGS
# =========================

SECRET_KEY=your-django-secret-key
DEBUG=True
ALLOWED_HOSTS=127.0.0.1,localhost


# =========================
# DATABASE (SUPABASE)
# =========================

DB_NAME=postgres
DB_USER=your-database-user
DB_PASSWORD=your-database-password
DB_HOST=your-supabase-host
DB_PORT=6543


# =========================
# DJANGO SUPERUSER
# =========================

DJANGO_SU_USERNAME=your-admin-username
DJANGO_SU_EMAIL=your-admin-email
DJANGO_SU_PASSWORD=your-admin-password


# =========================
# PAYSTACK (PAYMENTS)
# =========================

PAYSTACK_PUBLIC_KEY=your-paystack-public-key
PAYSTACK_SECRET_KEY=your-paystack-secret-key


# =========================
# RESEND (EMAIL SERVICE)
# =========================

RESEND_API_KEY=your-resend-api-key


# =========================
# CLOUDINARY (MEDIA STORAGE)
# =========================

CLOUD_NAME=your-cloudinary-cloud-name
API_KEY=your-cloudinary-api-key
API_SECRET=your-cloudinary-api-secret
```

**Important:**

- Never commit your actual `.env` file.
- Keep API keys, passwords, and secret credentials private.
- Set `DEBUG=False` in production.
- Configure `ALLOWED_HOSTS` with your actual deployment domains.
- Use valid credentials for Supabase, Paystack, Resend, and Cloudinary.

### 4. Run database migrations

```bash
python manage.py migrate
```

### 5. Automatic Superuser & Group Setup

Diddy includes an automated setup system implemented through Django signals.

Once the required environment variables are configured, the system automatically:

1. Creates the `Admin` and `Customer` Django groups if they don't already exist.
2. Creates the initial superuser using the credentials supplied in `.env`, if one does not already exist.
3. Assigns the automatically created superuser to the `Admin` group.

**No manual `createsuperuser` command is required for the initial administrator account.**

### 6. Collect static files

```bash
python manage.py collectstatic
```

### 7. Start the development server

```bash
python manage.py runserver
```

Open your browser and visit:

```text
http://127.0.0.1:8000/
```

---

## 🔐 Important Notes

- The default Django admin route has been customized from `/admin` to `/secret`.
- The customized admin URL provides an additional layer of obscurity but does not replace proper authentication and access controls.
- SQLite is used for local development.
- Supabase PostgreSQL is used for production database management.
- Cloudinary handles image and media storage.
- Resend handles application email delivery.
- Paystack integration is currently configured in **Test Mode**. No real transactions are processed.
- Initial administrator creation and group setup are automated through Django signals.
- Sensitive credentials are managed through environment variables.

---

## 📌 Project Status

- [x] E-commerce storefront
- [x] Customer authentication and profiles
- [x] Shopping cart and checkout
- [x] Order management and tracking
- [x] Administrative dashboard
- [x] Inventory management
- [x] Sales analytics
- [x] Automated superuser creation
- [x] Automatic Admin and Customer group creation
- [x] Automatic administrator group assignment
- [x] Paystack payment integration (Test Mode)
- [x] Cloudinary media storage
- [x] Resend email integration
- [ ] Live payment processing

---

## 🚀 Future Improvements

- Live payment processing
- Enhanced email automation
- Advanced product filtering and search
- Additional UI/UX enhancements
- Further performance and security optimizations

---

## 📄 License

All rights reserved.
