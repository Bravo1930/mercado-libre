"""Script de Inicialización y Siembra de Datos Demo para Pruebas Locales del ERP."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import uuid
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.core.security import hash_password
from src.models import Base
from src.models.product import Product, ProductVariant
from src.models.saas import SaaSPlan, SaaSSubscription
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User
from src.models.warehouse import Inventory, Warehouse

DB_FILE = Path("storage/meli_erp_dev.db").resolve()
DATABASE_URL = f"sqlite+aiosqlite:///{DB_FILE.as_posix()}"


async def seed():
    print(f"Inicializando base de datos local SQLite: {DB_FILE}")
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)

    # 1. Crear tablas en SQLite síncrono primero
    sync_url = f"sqlite:///{DB_FILE.as_posix()}"
    engine_sync = sa.create_engine(sync_url)
    Base.metadata.create_all(engine_sync)
    engine_sync.dispose()

    # 2. Conexión asíncrona para sembrar registros
    engine = create_async_engine(DATABASE_URL)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as session:
        # Verificar si ya existe usuario admin
        res = await session.execute(sa.select(User).where(User.email == "admin@erpmeli.com"))
        if res.scalar_one_or_none():
            print("La base de datos ya contiene datos semilla.")
            await engine.dispose()
            return

        print("Sembrando datos de demostración...")

        # Planes SaaS
        plan_basic = SaaSPlan(
            name="Básico",
            code="basic",
            monthly_price_mxn=999.0,
            annual_price_mxn=9990.0,
            max_users=2,
            max_meli_accounts=1,
            max_storage_mb=2048,
            max_monthly_orders=500,
            has_ai_assistant=False,
            has_automation_engine=False,
            is_active=True,
        )
        plan_pro = SaaSPlan(
            name="Profesional",
            code="pro",
            monthly_price_mxn=2499.0,
            annual_price_mxn=24990.0,
            max_users=10,
            max_meli_accounts=3,
            max_storage_mb=15360,
            max_monthly_orders=5000,
            has_ai_assistant=True,
            has_automation_engine=True,
            is_active=True,
        )
        plan_ent = SaaSPlan(
            name="Empresarial",
            code="enterprise",
            monthly_price_mxn=5999.0,
            annual_price_mxn=59990.0,
            max_users=50,
            max_meli_accounts=10,
            max_storage_mb=102400,
            max_monthly_orders=50000,
            has_ai_assistant=True,
            has_automation_engine=True,
            is_active=True,
        )
        session.add_all([plan_basic, plan_pro, plan_ent])
        await session.flush()

        # Tenant y Empresa
        tenant = Tenant(
            name="Organización Demo México",
            slug="demo-mexico",
            plan_tier="pro",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        company = Company(
            tenant_id=tenant.id,
            legal_name="Distribuidora Tech México S.A. de C.V.",
            rfc="DTM201010AB1",
            fiscal_regime="601 - General de Ley Personas Morales",
            is_active=True,
        )
        session.add(company)
        await session.flush()

        # Suscripción SaaS
        sub = SaaSSubscription(
            tenant_id=tenant.id,
            plan_id=plan_pro.id,
            status="active",
            current_period_start=datetime.now(timezone.utc),
            current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
        )
        session.add(sub)

        # Usuario Administrador
        admin_user = User(
            tenant_id=tenant.id,
            email="admin@erpmeli.com",
            password_hash=hash_password("Admin1234!"),
            full_name="Administrador General",
            role="platform_owner",
            is_superuser=True,
            is_active=True,
        )
        session.add(admin_user)
        await session.flush()

        # Acceso del usuario a la empresa
        cu = CompanyUser(
            user_id=admin_user.id,
            company_id=company.id,
            role="company_admin",
            is_active=True,
        )
        session.add(cu)

        # Almacén
        wh = Warehouse(
            company_id=company.id,
            name="Almacén Central CDMX",
            code="BOD-CDMX-01",
            warehouse_type="internal",
            address="Av. Insurgentes Sur 1602, Benito Juárez, CDMX",
            is_active=True,
        )
        session.add(wh)
        await session.flush()

        # Productos demo
        p1 = Product(
            company_id=company.id,
            name="Audífonos Bluetooth Inalámbricos Pro ANC",
            brand="SoundCore",
            model="ANC-2026",
            category="Electrónica / Audio",
            cost_price=320.0,
            sale_price=849.0,
            unit_of_measure="H87",
        )
        p2 = Product(
            company_id=company.id,
            name="Soporte Ergonómico de Laptop en Aluminio",
            brand="ErgoDesk",
            model="STAND-PRO",
            category="Computación / Accesorios",
            cost_price=180.0,
            sale_price=499.0,
            unit_of_measure="H87",
        )
        session.add_all([p1, p2])
        await session.flush()

        # Variantes
        v1 = ProductVariant(
            company_id=company.id,
            product_id=p1.id,
            variant_name="Negro Mate",
            sku="AUD-ANC-BLK",
            barcode_ean="7501234567890",
            sale_price=849.0,
            cogs_cost=320.0,
            is_active=True,
        )
        v2 = ProductVariant(
            company_id=company.id,
            product_id=p2.id,
            variant_name="Plata Espacial",
            sku="SOP-LAP-SLV",
            barcode_ean="7509876543210",
            sale_price=499.0,
            cogs_cost=180.0,
            is_active=True,
        )
        session.add_all([v1, v2])
        await session.flush()

        # Inventario
        inv1 = Inventory(
            warehouse_id=wh.id,
            variant_id=v1.id,
            quantity_on_hand=50,
            quantity_reserved=5,
            quantity_blocked=0,
            quantity_available=45,
            safety_stock=10,
            min_stock=5,
            location_bin="Pasillo A - Rack 03 - Nivel 2",
        )
        inv2 = Inventory(
            warehouse_id=wh.id,
            variant_id=v2.id,
            quantity_on_hand=120,
            quantity_reserved=12,
            quantity_blocked=0,
            quantity_available=108,
            safety_stock=15,
            min_stock=10,
            location_bin="Pasillo B - Rack 01 - Nivel 1",
        )
        session.add_all([inv1, inv2])

        await session.commit()
        print("Base de datos local inicializada exitosamente con datos demo.")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
