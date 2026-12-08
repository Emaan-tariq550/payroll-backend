"""PaySphere Flask API.

This API reuses the existing OOP classes in main.py.
Run this file from the backend folder with: python server.py
"""
import os
import tempfile
from functools import wraps

from flask import Flask, jsonify, request, session, send_file
from flask_cors import CORS

from main import (
    PayrollApp, AuthSystem, FullTimeEmployee, PartTimeEmployee,
    ValidationError, AuthenticationError, PermissionError as PaySpherePermissionError,
    NotFoundError, StorageError, Payslip
)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("PAYSPHERE_SECRET_KEY", "change-this-local-development-key")
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True

CORS(
    app,
    resources={
        r"/api/*": {
            "origins": [
                "https://payroll-frontend-rho-seven.vercel.app"
            ]
        }
    },
    supports_credentials=True
)

def get_app():
    """Reload JSON data for each request so changes are always current."""
    return PayrollApp()

def data():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else {}

def pick(values, *keys, default=""):
    for key in keys:
        if values.get(key) is not None:
            return values[key]
    return default

def json_error(message, status):
    return jsonify({"success": False, "message": str(message)}), status

def load_current_app():
    payroll_app = get_app()
    username = session.get("username")
    if not username:
        raise AuthenticationError("Please log in to continue.")
    record = next((u for u in payroll_app.files.data["users"]
                   if u.get("username", "").lower() == username.lower()), None)
    if not record:
        session.clear()
        raise AuthenticationError("Your account could not be found. Please log in again.")
    auth = payroll_app.auth
    user = auth._make_user_object(record)
    if user.status != "active":
        session.clear()
        raise AuthenticationError("This account is not active.")
    auth.current_user = user
    return payroll_app

def protected(admin_only=False):
    def decorator(function):
        @wraps(function)
        def wrapper(*args, **kwargs):
            try:
                payroll_app = load_current_app()
                if admin_only:
                    payroll_app.auth.require_admin()
                return function(payroll_app, *args, **kwargs)
            except AuthenticationError as error:
                return json_error(error, 401)
            except PaySpherePermissionError as error:
                return json_error(error, 403)
            except ValidationError as error:
                return json_error(error, 400)
            except NotFoundError as error:
                return json_error(error, 404)
            except StorageError as error:
                app.logger.exception("Storage error")
                return json_error(error, 500)
            except (TypeError, ValueError, KeyError) as error:
                return json_error("Invalid request: " + str(error), 400)
        return wrapper
    return decorator

@app.get("/api/health")
def health():
    return jsonify({"success": True, "message": "PaySphere API is running."})

@app.post("/api/auth/register")
def register():
    values = data()
    try:
        payroll_app = get_app()
        role = payroll_app.auth.register(
            pick(values, "full_name", "fullName"),
            pick(values, "username"),
            pick(values, "email"),
            pick(values, "password"),
            pick(values, "confirm_password", "confirmPassword")
        )
        return jsonify({"success": True, "role": role, "status": "pending",
                        "message": "Registration submitted. Your HR Staff account is pending Super Admin approval."}), 201
    except ValidationError as error:
        return json_error(error, 400)
    except StorageError as error:
        app.logger.exception("Registration storage error")
        return json_error(error, 500)

@app.post("/api/auth/login")
def login():
    values = data()
    try:
        payroll_app = get_app()
        identity = pick(values, "identity", "username", "username_or_email", "email")
        user = payroll_app.auth.login(identity, pick(values, "password"))
        session.clear()
        session["username"] = user.username
        return jsonify({"success": True, "message": "Login successful.",
                        "user": {"fullName": user.full_name, "username": user.username,
                                 "email": user.email, "role": user.role, "status": user.status}})
    except (ValidationError, AuthenticationError) as error:
        return json_error(error, 401)
    except StorageError as error:
        app.logger.exception("Login storage error")
        return json_error(error, 500)

@app.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify({"success": True, "message": "Logged out successfully."})

@app.get("/api/auth/me")
@protected()
def me(payroll_app):
    user = payroll_app.auth.current_user
    return jsonify({"success": True, "user": {"fullName": user.full_name,
        "username": user.username, "email": user.email, "role": user.role,
        "status": user.status}})

@app.get("/api/dashboard")
@protected()
def dashboard(payroll_app):
    role = payroll_app.auth.current_user.role
    employees = payroll_app.files.data["employees"]
    accounts = payroll_app.files.data["users"]
    payroll_records = payroll_app.files.data["payroll"]
    full_time = sum(e.get("employee_type") == "Full-Time" for e in employees)
    part_time = sum(e.get("employee_type") == "Part-Time" for e in employees)
    total_amount = sum(r.get("salary", {}).get("net_salary", 0) for r in payroll_records)
    if role == "Admin":
        stats = {"totalEmployees": len(employees),
                 "totalHRStaff": sum(u.get("role") == "HR Staff" for u in accounts),
                 "totalPayrollProcessed": len(payroll_records),
                 "totalPayrollAmount": round(total_amount, 2)}
    else:
        stats = {"totalEmployees": len(employees), "fullTimeEmployees": full_time,
                 "partTimeEmployees": part_time,
                 "monthlyPayroll": round(total_amount, 2)}
    return jsonify({"success": True, "role": role, "stats": stats,
                    "recentPayroll": payroll_records[-5:][::-1]})

@app.get("/api/accounts")
@protected(admin_only=True)
def list_accounts(payroll_app):
    return jsonify({"success": True, "accounts": payroll_app.accounts.list_accounts()})

@app.patch("/api/accounts/<username>/status")
@protected(admin_only=True)
def update_account_status(payroll_app, username):
    status = pick(data(), "status")
    message = payroll_app.accounts.change_status(username, status)
    return jsonify({"success": True, "message": message})

@app.get("/api/employees")
@protected()
def list_employees(payroll_app):
    employees = [item.to_dict() for item in payroll_app.employees.all_employees()]
    return jsonify({"success": True, "employees": employees})

@app.post("/api/employees")
@protected()
def add_employee(payroll_app):
    values = data()
    kind = pick(values, "employee_type", "employeeType")
    common = (pick(values, "employee_id", "employeeId"),
              pick(values, "name", "full_name"),
              pick(values, "designation"), pick(values, "contact", "phone"))
    if kind == "Full-Time":
        employee = FullTimeEmployee(*common,
            pick(values, "monthly_basic_salary", "basic_salary"),
            pick(values, "overtime_rate", default=0))
    elif kind == "Part-Time":
        employee = PartTimeEmployee(*common,
            pick(values, "hourly_rate"),
            pick(values, "overtime_multiplier", default=1.5))
    else:
        raise ValidationError("Employee type must be Full-Time or Part-Time.")
    message = payroll_app.employees.add_employee(employee)
    return jsonify({"success": True, "message": message, "employee": employee.to_dict()}), 201

@app.put("/api/employees/<employee_id>")
@protected()
def update_employee(payroll_app, employee_id):
    values = data()
    current = payroll_app.employees.find(employee_id)
    pay_value = (pick(values, "monthly_basic_salary", "basic_salary")
                 if current.to_dict()["employee_type"] == "Full-Time"
                 else pick(values, "hourly_rate"))
    overtime_value = (pick(values, "overtime_rate", default=0)
                      if current.to_dict()["employee_type"] == "Full-Time"
                      else pick(values, "overtime_multiplier", default=1.5))
    message = payroll_app.employees.update_employee(
        employee_id, pick(values, "name", default=current.name),
        pick(values, "designation", default=current.designation),
        pick(values, "contact", default=current.contact),
        pay_value, overtime_value)
    return jsonify({"success": True, "message": message})

@app.delete("/api/employees/<employee_id>")
@protected(admin_only=True)
def delete_employee(payroll_app, employee_id):
    message = payroll_app.employees.delete_employee(employee_id)
    return jsonify({"success": True, "message": message})

@app.post("/api/payroll/calculate")
@protected()
def calculate_payroll(payroll_app):
    values = data()
    employee, month, salary = payroll_app.payroll.calculate_salary(
        pick(values, "employee_id"), pick(values, "payment_month"),
        pick(values, "overtime_hours", default=0),
        pick(values, "other_deductions", default=0),
        pick(values, "tax_rate", default=0),
        pick(values, "working_hours") if "working_hours" in values else None)
    return jsonify({"success": True, "employee": employee.to_dict(),
                    "payment_month": month, "salary": salary})

@app.post("/api/payroll/process")
@protected()
def process_payroll(payroll_app):
    values = data()
    record = payroll_app.payroll.process_payroll(
        pick(values, "employee_id"), pick(values, "payment_month"),
        pick(values, "overtime_hours", default=0),
        pick(values, "other_deductions", default=0),
        pick(values, "tax_rate", default=0),
        pick(values, "working_hours") if "working_hours" in values else None)
    return jsonify({"success": True, "message": "Payroll processed successfully.",
                    "record": record}), 201

@app.get("/api/payroll/history")
@protected()
def payroll_history(payroll_app):
    records = payroll_app.payroll.history(
        request.args.get("employee_id"), request.args.get("payment_month"))
    return jsonify({"success": True, "records": records[::-1]})

@app.get("/api/payroll/summary")
@protected()
def payroll_summary(payroll_app):
    month = request.args.get("payment_month")
    if not month:
        raise ValidationError("Select a payroll month.")
    return jsonify({"success": True, "summary": payroll_app.payroll.monthly_summary(month)})

@app.get("/api/payroll/<record_id>/payslip")
@protected()
def download_payslip(payroll_app, record_id):
    record = next((r for r in payroll_app.files.data["payroll"]
                   if r.get("record_id") == record_id), None)
    if not record:
        raise NotFoundError("Payslip record not found.")
    employee = next((e for e in payroll_app.files.data["employees"]
                     if e.get("employee_id", "").lower() == record["employee_id"].lower()), None)
    if not employee:
        employee = {"employee_id": record["employee_id"],
                    "name": record["employee_name"], "designation": record["designation"],
                    "employee_type": record["employee_type"]}
    slip = Payslip(employee, record["payment_month"], record["salary"])
    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    slip.export_pdf(path)
    return send_file(path, as_attachment=True,
        download_name=f"Payslip_{record['employee_id']}_{record['payment_month']}.pdf",
        mimetype="application/pdf")

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
