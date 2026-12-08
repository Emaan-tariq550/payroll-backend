
"""
PaySphere - Flask API Server
Connects the existing OOP main.py backend with the frontend.
Run: python server.py
"""

import os
import secrets
import tempfile
from datetime import datetime
from functools import wraps

from flask import Flask, jsonify, request, session, send_file
from flask_cors import CORS

from main import (
    AppConfig,
    FileManager,
    AuthSystem,
    AccountManager,
    EmployeeService,
    FullTimeEmployee,
    PartTimeEmployee,
    Employee,
    Payslip,
    Validator,
    AppError,
    ValidationError,
    AuthenticationError,
    PermissionError as PaySpherePermissionError,
    NotFoundError,
    StorageError
)


# ============================================================
# FLASK CONFIGURATION
# ============================================================

app = Flask(__name__)

app.config["SECRET_KEY"] = os.environ.get(
    "PAYSPHERE_SECRET_KEY",
    "change-this-secret-before-deployment"
)

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "None"
app.config["SESSION_COOKIE_SECURE"] = True
app.config["PERMANENT_SESSION_LIFETIME"] = 3600

FRONTEND_URL = os.environ.get(
    "FRONTEND_URL",
    "https://payroll-frontend-n7p1.vercel.app"
)

CORS(
    app,
    resources={
        r"/api/*": {
            "origins": [FRONTEND_URL]
        }
    },
    supports_credentials=True,
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"]
)


# ============================================================
# APPLICATION SERVICES
# ============================================================

def get_services():

    files = FileManager()

    auth = AuthSystem(files)

    accounts = AccountManager(files, auth)

    employees = EmployeeService(files, auth)

    return files, auth, accounts, employees


def get_data():

    value = request.get_json(silent=True)

    return value if isinstance(value, dict) else {}


def pick(data, *keys, default=None):

    for key in keys:

        if key in data and data[key] is not None:
            return data[key]

    return default


def success(message=None, **kwargs):

    result = {"success": True}

    if message:
        result["message"] = message

    result.update(kwargs)

    return jsonify(result)


def error_response(message, status):

    return jsonify({
        "success": False,
        "message": str(message)
    }), status


# ============================================================
# AUTHENTICATION AND SESSION MANAGEMENT
# ============================================================

def load_current_user():

    username = session.get("username")

    if not username:
        raise AuthenticationError(
            "Please log in to continue."
        )

    files, auth, accounts, employees = get_services()

    record = next(
        (
            user for user in files.data["users"]
            if user["username"].lower() == username.lower()
        ),
        None
    )

    if not record:
        session.clear()

        raise AuthenticationError(
            "Account not found. Please log in again."
        )

    user = auth._make_user_object(record)

    if user.status != "active":
        session.clear()

        raise AuthenticationError(
            "Your account is not active."
        )

    auth.current_user = user

    return files, auth, accounts, employees


def protected(admin_only=False):

    def decorator(function):

        @wraps(function)
        def wrapper(*args, **kwargs):

            try:

                services = load_current_user()

                files, auth, accounts, employees = services

                if admin_only:
                    auth.require_admin()

                return function(
                    files,
                    auth,
                    accounts,
                    employees,
                    *args,
                    **kwargs
                )

            except AuthenticationError as e:
                return error_response(e, 401)

            except PaySpherePermissionError as e:
                return error_response(e, 403)

            except ValidationError as e:
                return error_response(e, 400)

            except NotFoundError as e:
                return error_response(e, 404)

            except StorageError as e:
                app.logger.exception("Storage error")
                return error_response(e, 500)

            except AppError as e:
                return error_response(e, 400)

            except (TypeError, ValueError, KeyError) as e:
                return error_response(
                    "Invalid request: " + str(e), 400
                )

            except Exception:
                app.logger.exception("Unexpected API error")

                return error_response(
                    "An unexpected server error occurred.", 500
                )

        return wrapper

    return decorator


# ============================================================
# HEALTH CHECK
# ============================================================

@app.route("/api/health", methods=["GET"])
def health():

    return jsonify({
        "status": "success",
        "message": "PaySphere Backend is running"
    }), 200


# ============================================================
# AUTHENTICATION ROUTES
# ============================================================

@app.route("/api/auth/register", methods=["POST"])
def register():

    try:

        data = get_data()

        files, auth, accounts, employees = get_services()

        role = auth.register(
            pick(data, "full_name", "fullName"),
            pick(data, "username"),
            pick(data, "email"),
            pick(data, "password"),
            pick(data, "confirm_password", "confirmPassword")
        )

        return success(
            "Registration submitted. Await Admin approval.",
            role=role,
            status="pending"
        ), 201

    except ValidationError as e:
        return error_response(e, 400)

    except StorageError as e:
        app.logger.exception("Registration storage error")
        return error_response(e, 500)


@app.route("/api/auth/login", methods=["POST"])
def login():

    try:

        data = get_data()

        files, auth, accounts, employees = get_services()

        identity = pick(
            data,
            "identity",
            "username",
            "username_or_email",
            "email"
        )

        password = pick(data, "password")

        user = auth.login(identity, password)

        session.clear()

        session["username"] = user.username

        session.permanent = True

        return success(
            "Login successful.",
            user={
                "fullName": user.full_name,
                "username": user.username,
                "email": user.email,
                "role": user.role,
                "status": user.status
            }
        )

    except (ValidationError, AuthenticationError) as e:
        return error_response(e, 401)

    except StorageError as e:
        app.logger.exception("Login storage error")
        return error_response(e, 500)


@app.route("/api/auth/logout", methods=["POST"])
def logout():

    session.clear()

    return success("Logged out successfully.")


@app.route("/api/auth/me", methods=["GET"])
@protected()
def current_user(files, auth, accounts, employees):

    user = auth.current_user

    return success(
        user={
            "fullName": user.full_name,
            "username": user.username,
            "email": user.email,
            "role": user.role,
            "status": user.status
        }
    )


# ============================================================
# DASHBOARD
# ============================================================

@app.route("/api/dashboard", methods=["GET"])
@protected()
def dashboard(files, auth, accounts, employees):

    employee_records = files.data["employees"]

    payroll_records = files.data["payroll"]

    user_records = files.data["users"]

    full_time = sum(
        e["employee_type"] == "Full-Time"
        for e in employee_records
    )

    part_time = sum(
        e["employee_type"] == "Part-Time"
        for e in employee_records
    )

    total_net = sum(
        r["salary"]["net_salary"]
        for r in payroll_records
    )

    stats = {
        "totalEmployees": len(employee_records),
        "fullTimeEmployees": full_time,
        "partTimeEmployees": part_time,
        "totalPayrollProcessed": len(payroll_records),
        "totalPayrollAmount": round(total_net, 2)
    }

    if auth.current_user.role == "Admin":

        stats["totalHRStaff"] = sum(
            u["role"] == "HR Staff"
            for u in user_records
        )

    return success(
        role=auth.current_user.role,
        stats=stats,
        recentPayroll=payroll_records[-5:][::-1]
    )


# ============================================================
# ACCOUNT MANAGEMENT - ADMIN ONLY
# ============================================================

@app.route("/api/accounts", methods=["GET"])
@protected(admin_only=True)
def list_accounts(files, auth, accounts, employees):

    return success(
        accounts=accounts.list_accounts()
    )


@app.route("/api/accounts/<username>/status", methods=["PATCH"])
@protected(admin_only=True)
def update_account_status(
    files, auth, accounts, employees, username
):

    status = pick(get_data(), "status")

    message = accounts.change_status(username, status)

    return success(message)


# ============================================================
# EMPLOYEE MANAGEMENT
# ============================================================

@app.route("/api/employees", methods=["GET"])
@protected()
def list_employees(files, auth, accounts, employees):

    records = [
        employee.to_dict()
        for employee in employees.all_employees()
    ]

    return success(employees=records)


@app.route("/api/employees/<employee_id>", methods=["GET"])
@protected()
def get_employee(
    files, auth, accounts, employees, employee_id
):

    employee = employees.find(employee_id)

    return success(employee=employee.to_dict())


@app.route("/api/employees", methods=["POST"])
@protected()
def add_employee(files, auth, accounts, employees):

    data = get_data()

    kind = pick(data, "employee_type", "employeeType")

    common = (
        pick(data, "employee_id", "employeeId"),
        pick(data, "name", "full_name"),
        pick(data, "designation"),
        pick(data, "contact", "phone")
    )

    if kind == "Full-Time":

        employee = FullTimeEmployee(
            *common,
            pick(data, "monthly_basic_salary", "basic_salary"),
            pick(data, "overtime_rate")
        )

    elif kind == "Part-Time":

        employee = PartTimeEmployee(
            *common,
            pick(data, "hourly_rate"),
            pick(data, "overtime_multiplier", default=1.5)
        )

    else:

        raise ValidationError(
            "Employee type must be Full-Time or Part-Time."
        )

    message = employees.add_employee(employee)

    return success(
        message,
        employee=employee.to_dict()
    ), 201


@app.route("/api/employees/<employee_id>", methods=["PUT"])
@protected()
def update_employee(
    files, auth, accounts, employees, employee_id
):

    data = get_data()

    current = employees.find(employee_id)

    name = pick(data, "name", default=current.name)

    designation = pick(
        data, "designation", default=current.designation
    )

    contact = pick(
        data, "contact", default=current.contact
    )

    if isinstance(current, FullTimeEmployee):

        pay_value = pick(
            data,
            "monthly_basic_salary",
            "basic_salary",
            default=current.monthly_basic_salary
        )

        overtime_value = pick(
            data,
            "overtime_rate",
            default=current.overtime_rate
        )

        overtime_multiplier = 1.5

    else:

        pay_value = pick(
            data,
            "hourly_rate",
            default=current.hourly_rate
        )

        overtime_value = None

        overtime_multiplier = pick(
            data,
            "overtime_multiplier",
            default=current.overtime_multiplier
        )

    message = employees.update_employee(
        employee_id,
        name,
        designation,
        contact,
        pay_value,
        overtime_value,
        overtime_multiplier
    )

    return success(message)


@app.route("/api/employees/<employee_id>", methods=["DELETE"])
@protected(admin_only=True)
def delete_employee(
    files, auth, accounts, employees, employee_id
):

    message = employees.delete_employee(employee_id)

    return success(message)


# ============================================================
# PAYROLL CALCULATION HELPER
# ============================================================

def calculate_payroll_data(
    employee,
    data,
    payment_month=None
):

    month = Validator.month(
        payment_month or pick(data, "payment_month", "paymentMonth")
    )

    overtime_hours = Validator.hours(
        pick(data, "overtime_hours", "overtimeHours", default=0),
        "Overtime hours"
    )

    other_deductions = Validator.positive_number(
        pick(data, "other_deductions", "otherDeductions", default=0),
        "Other deductions",
        True
    )

    tax_rate = Validator.positive_number(
        pick(
            data,
            "tax_rate",
            default=os.environ.get("PAYSPHERE_TAX_RATE", "0")
        ),
        "Tax rate",
        True
    )

    if tax_rate > 100:
        raise ValidationError("Tax rate cannot exceed 100%.")

    if isinstance(employee, PartTimeEmployee):

        working_hours = Validator.hours(
            pick(data, "working_hours", "workingHours"),
            "Total working hours"
        )

        salary = employee.calculate_salary(
            working_hours=working_hours,
            overtime_hours=overtime_hours,
            other_deductions=other_deductions,
            tax_rate=tax_rate
        )

    else:

        salary = employee.calculate_salary(
            overtime_hours=overtime_hours,
            other_deductions=other_deductions,
            tax_rate=tax_rate
        )

    return month, salary


# ============================================================
# PAYROLL CALCULATE - PREVIEW ONLY
# ============================================================

@app.route("/api/payroll/calculate", methods=["POST"])
@protected()
def calculate_payroll(files, auth, accounts, employees):

    data = get_data()

    employee_id = pick(data, "employee_id", "employeeId")

    employee = employees.find(employee_id)

    month, salary = calculate_payroll_data(
        employee,
        data
    )

    return success(
        employee=employee.to_dict(),
        payment_month=month,
        salary=salary,
        saved=False
    )


# ============================================================
# PROCESS PAYROLL - PERMANENT STORAGE
# ============================================================

@app.route("/api/payroll/process", methods=["POST"])
@protected()
def process_payroll(files, auth, accounts, employees):

    data = get_data()

    employee_id = pick(data, "employee_id", "employeeId")

    employee = employees.find(employee_id)

    month, salary = calculate_payroll_data(
        employee,
        data
    )

    # Prevent duplicate payroll for same employee and month.

    for record in files.data["payroll"]:

        if (
            record["employee_id"].lower() == employee_id.lower()
            and record["payment_month"] == month
        ):

            raise ValidationError(
                "Payroll for this employee and month is already processed."
            )

    record = {
        "record_id": "PAY-" + secrets.token_hex(5).upper(),

        "employee_id": employee.employee_id,

        "employee_name": employee.name,

        "designation": employee.designation,

        "employee_type": (
            "Full-Time"
            if isinstance(employee, FullTimeEmployee)
            else "Part-Time"
        ),

        "payment_month": month,

        "processing_date": datetime.now().strftime(
            "%Y-%m-%d %H:%M:%S"
        ),

        "salary": salary
    }

    files.data["payroll"].append(record)

    try:

        files.save("payroll")

    except Exception:

        files.data["payroll"].remove(record)

        raise

    return success(
        "Payroll processed successfully.",
        record=record
    ), 201


# ============================================================
# PAYROLL HISTORY
# ============================================================

@app.route("/api/payroll/history", methods=["GET"])
@protected()
def payroll_history(files, auth, accounts, employees):

    employee_id = request.args.get("employee_id")

    payment_month = request.args.get("payment_month")

    records = files.data["payroll"]

    if employee_id:

        records = [
            r for r in records
            if r["employee_id"].lower() == employee_id.lower()
        ]

    if payment_month:

        payment_month = Validator.month(payment_month)

        records = [
            r for r in records
            if r["payment_month"] == payment_month
        ]

    return success(
        records=records[::-1]
    )


@app.route("/api/payroll/history/<employee_id>", methods=["GET"])
@protected()
def employee_payroll_history(
    files, auth, accounts, employees, employee_id
):

    records = [
        r for r in files.data["payroll"]
        if r["employee_id"].lower() == employee_id.lower()
    ]

    return success(records=records[::-1])


# ============================================================
# MONTHLY PAYROLL SUMMARY
# ============================================================

@app.route("/api/payroll/summary", methods=["GET"])
@protected()
def payroll_summary(files, auth, accounts, employees):

    month = request.args.get("payment_month")

    month = Validator.month(month)

    records = [
        r for r in files.data["payroll"]
        if r["payment_month"] == month
    ]

    total_gross = sum(
        r["salary"]["gross_salary"]
        for r in records
    )

    total_tax = sum(
        r["salary"]["tax_deduction"]
        for r in records
    )

    other_deductions = sum(
        r["salary"]["other_deductions"]
        for r in records
    )

    total_deductions = sum(
        r["salary"]["total_deductions"]
        for r in records
    )

    total_net = sum(
        r["salary"]["net_salary"]
        for r in records
    )

    summary = {
        "payment_month": month,
        "total_employees_paid": len(records),
        "total_gross_salaries": round(total_gross, 2),
        "total_tax_deductions": round(total_tax, 2),
        "total_other_deductions": round(other_deductions, 2),
        "total_deductions": round(total_deductions, 2),
        "total_net_salaries": round(total_net, 2)
    }

    return success(summary=summary)


# ============================================================
# PAYSLIP PDF DOWNLOAD
# ============================================================

@app.route(
    "/api/payroll/<record_id>/payslip",
    methods=["GET"]
)
@protected()
def download_payslip(
    files, auth, accounts, employees, record_id
):

    record = next(
        (
            r for r in files.data["payroll"]
            if r["record_id"] == record_id
        ),
        None
    )

    if not record:

        raise NotFoundError("Payslip record not found.")

    employee_data = {
        "employee_id": record["employee_id"],
        "name": record["employee_name"],
        "designation": record["designation"],
        "employee_type": record["employee_type"]
    }

    slip = Payslip(
        employee_data,
        record["payment_month"],
        record["salary"]
    )

    fd, path = tempfile.mkstemp(suffix=".pdf")

    os.close(fd)

    try:

        slip.export_pdf(path)

        return send_file(
            path,
            as_attachment=True,
            download_name=(
                f"Payslip_{record['employee_id']}_"
                f"{record['payment_month']}.pdf"
            ),
            mimetype="application/pdf"
        )

    except Exception:

        if os.path.exists(path):
            os.remove(path)

        raise


# ============================================================
# ERROR HANDLERS
# ============================================================

@app.errorhandler(404)
def not_found(error):

    if request.path.startswith("/api/"):
        return error_response("API endpoint not found.", 404)

    return "PaySphere API is running.", 404


@app.errorhandler(405)
def method_not_allowed(error):

    return error_response(
        "This HTTP method is not allowed for this endpoint.",
        405
    )


# ============================================================
# RUN SERVER
# ============================================================

if __name__ == "__main__":

    print("=" * 45)
    print("          PAYSPHERE FLASK API")
    print("=" * 45)

    print("Server starting...")

    print("Health: http://127.0.0.1:5000/api/health")

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )
