import os
import re
import json
import hmac
import hashlib
import secrets
import shutil
import tempfile
import math
from abc import ABC, abstractmethod
from datetime import datetime
from getpass import getpass


# ============================================================
# PAYSPHERE - EMPLOYEE PAYROLL MANAGEMENT SYSTEM
# Single-file Python OOP project
# Data files are created automatically in the same folder.
# ============================================================


class AppConfig:
    APP_NAME = "PaySphere"
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    USERS_FILE = os.path.join(BASE_DIR, "users.json")
    EMPLOYEES_FILE = os.path.join(BASE_DIR, "employees.json")
    PAYROLL_FILE = os.path.join(BASE_DIR, "payroll_records.json")
    PASSWORD_ITERATIONS = 200_000
    MIN_PASSWORD_LENGTH = 8


# ------------------------- Exceptions -----------------------

class AppError(Exception):
    """Base class for application errors."""


class ValidationError(AppError):
    pass


class AuthenticationError(AppError):
    pass


class PermissionError(AppError):
    pass


class NotFoundError(AppError):
    pass


class StorageError(AppError):
    pass


# ------------------------- Validation -----------------------

class Validator:
    @staticmethod
    def required(value, field_name):
        value = str(value).strip()
        if not value:
            raise ValidationError(field_name + " cannot be empty.")
        return value

    @staticmethod
    def email(value):
        value = Validator.required(value, "Email").lower()
        pattern = r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
        if not re.match(pattern, value):
            raise ValidationError("Please enter a valid email address.")
        return value

    @staticmethod
    def username(value):
        value = Validator.required(value, "Username")
        if not re.match(r"^[A-Za-z0-9_.-]{3,30}$", value):
            raise ValidationError(
                "Username must be 3-30 characters and use letters, numbers, dot, _ or -."
            )
        return value

    @staticmethod
    def password(value):
        if len(value) < AppConfig.MIN_PASSWORD_LENGTH:
            raise ValidationError(
                "Password must contain at least "
                + str(AppConfig.MIN_PASSWORD_LENGTH) + " characters."
            )
        return value

    @staticmethod
    def positive_number(value, field_name, allow_zero=False):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValidationError(field_name + " must be a number.")
        if not math.isfinite(number):
            raise ValidationError(field_name + " must be a finite number.")
        if number < 0 or (not allow_zero and number == 0):
            raise ValidationError(field_name + " must be " +
                                  ("zero or greater." if allow_zero else "greater than zero."))
        return round(number, 2)

    @staticmethod
    def hours(value, field_name):
        number = Validator.positive_number(value, field_name, True)
        if number > 744:
            raise ValidationError(field_name + " cannot be more than 744 hours in a month.")
        return number

    @staticmethod
    def month(value):
        value = Validator.required(value, "Payment month")
        try:
            datetime.strptime(value, "%Y-%m")
        except ValueError:
            raise ValidationError("Payment month must use YYYY-MM format, for example 2026-12.")
        return value

    @staticmethod
    def contact(value):
        value = Validator.required(value, "Contact")
        if not re.match(r"^\+?[0-9][0-9 ()-]{5,19}$", value):
            raise ValidationError(
                "Contact must be a phone number using digits and optional +, spaces, - or brackets."
            )
        digit_count = len(re.sub(r"\D", "", value))
        if digit_count < 7 or digit_count > 15:
            raise ValidationError("Contact number must contain 7-15 digits.")
        return value

    @staticmethod
    def employee_id(value):
        value = Validator.required(value, "Employee ID")
        if not re.match(r"^[A-Za-z0-9_-]{2,20}$", value):
            raise ValidationError("Employee ID must be 2-20 letters, numbers, _ or -.")
        return value


# ------------------------- File Handling --------------------

class FileManager:
    def __init__(self):
        self.files = {
            "users": AppConfig.USERS_FILE,
            "employees": AppConfig.EMPLOYEES_FILE,
            "payroll": AppConfig.PAYROLL_FILE
        }
        self.data = {}
        self.load_all()

    def _validate_list(self, data, file_label):
        if not isinstance(data, list):
            raise StorageError(file_label + " must contain a JSON list.")
        for item in data:
            if not isinstance(item, dict):
                raise StorageError(file_label + " contains an invalid record.")
        return data

    def _load(self, key):
        path = self.files[key]
        if not os.path.exists(path):
            self._write_json(path, [])
            return []

        try:
            with open(path, "r", encoding="utf-8") as file:
                data = json.load(file)
        except json.JSONDecodeError:
            backup = path + ".corrupt-" + datetime.now().strftime("%Y%m%d-%H%M%S")
            try:
                shutil.copy2(path, backup)
            except OSError:
                pass
            raise StorageError(
                path + " contains invalid JSON. A backup was attempted at " +
                backup + ". The original file was not overwritten. Fix the file and restart."
            )
        except OSError as error:
            raise StorageError("Could not read " + path + ": " + str(error))

        return self._validate_list(data, path)

    def _write_json(self, path, data):
        folder = os.path.dirname(os.path.abspath(path))
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=folder, delete=False
            ) as temporary:
                json.dump(data, temporary, indent=4, ensure_ascii=False)
                temporary.write("\n")
                temporary_path = temporary.name
            os.replace(temporary_path, path)
        except OSError as error:
            if temporary_path and os.path.exists(temporary_path):
                os.remove(temporary_path)
            raise StorageError("Could not save " + path + ": " + str(error))

    def load_all(self):
        self.data = {
            "users": self._load("users"),
            "employees": self._load("employees"),
            "payroll": self._load("payroll")
        }
        self.validate_all()

    def validate_all(self):
        # Validate every field before the application uses or saves stored data.
        def require_text(record, field, file_name):
            value = record.get(field)
            if not isinstance(value, str) or not value.strip():
                raise StorageError(file_name + " has a missing or invalid " + field + ".")

        def require_number(record, field, file_name, allow_zero=False):
            value = record.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise StorageError(file_name + " has an invalid " + field + ".")
            try:
                finite = math.isfinite(value)
            except (OverflowError, TypeError):
                finite = False
            if not finite or value < 0 or (not allow_zero and value == 0):
                raise StorageError(file_name + " has an invalid " + field + ".")

        # Users
        usernames, emails = set(), set()
        for user in self.data["users"]:
            for field in ("full_name", "username", "email", "salt", "password_hash", "role"):
                require_text(user, field, "users.json")
            username = user["username"].lower()
            email = user["email"].lower()
            if not re.match(r"^[A-Za-z0-9_.-]{3,30}$", user["username"]):
                raise StorageError("users.json contains an invalid username.")
            if not re.match(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$", user["email"]):
                raise StorageError("users.json contains an invalid email.")
            if user["role"] not in ("Admin", "HR Staff"):
                raise StorageError("users.json contains an invalid user role.")
            if user.get("status", "active") not in ("pending", "active", "inactive"):
                raise StorageError("users.json contains an invalid account status.")
            try:
                salt = bytes.fromhex(user["salt"])
                digest = bytes.fromhex(user["password_hash"])
            except ValueError:
                raise StorageError("users.json contains invalid password security data.")
            if len(salt) != 16 or len(digest) != 32:
                raise StorageError("users.json contains invalid password security data.")
            if username in usernames:
                raise StorageError("users.json contains duplicate usernames.")
            if email in emails:
                raise StorageError("users.json contains duplicate email addresses.")
            usernames.add(username)
            emails.add(email)

        if sum(1 for user in self.data["users"] if user["role"] == "Admin") > 1:
            raise StorageError("users.json cannot contain more than one Super Admin account.")

        # Employees
        employee_ids = set()
        for employee in self.data["employees"]:
            for field in ("employee_id", "name", "designation", "contact", "employee_type"):
                require_text(employee, field, "employees.json")
            try:
                Validator.contact(employee["contact"])
            except ValidationError:
                raise StorageError("employees.json contains an invalid contact number.")
            employee_id = employee["employee_id"].lower()
            if not re.match(r"^[A-Za-z0-9_-]{2,20}$", employee["employee_id"]):
                raise StorageError("employees.json contains an invalid employee_id.")
            if employee["employee_type"] == "Full-Time":
                require_number(employee, "monthly_basic_salary", "employees.json")
                require_number(employee, "overtime_rate", "employees.json", True)
            elif employee["employee_type"] == "Part-Time":
                require_number(employee, "hourly_rate", "employees.json")
                if "overtime_multiplier" in employee:
                    require_number(employee, "overtime_multiplier", "employees.json")
            else:
                raise StorageError("employees.json contains an invalid employee_type.")
            if employee_id in employee_ids:
                raise StorageError("employees.json contains duplicate employee IDs.")
            employee_ids.add(employee_id)

        # Processed payroll records
        record_ids, payroll_keys = set(), set()
        salary_fields = (
            "basic_or_regular_pay", "overtime_pay", "gross_salary",
            "tax_deduction", "other_deductions", "total_deductions", "net_salary"
        )
        for record in self.data["payroll"]:
            for field in ("record_id", "employee_id", "employee_name", "designation",
                          "employee_type", "payment_month", "processing_date"):
                require_text(record, field, "payroll_records.json")
            if not re.match(r"^PAY-[A-F0-9]{10}$", record["record_id"]):
                raise StorageError("payroll_records.json contains an invalid record_id.")
            if record["employee_type"] not in ("Full-Time", "Part-Time"):
                raise StorageError("payroll_records.json contains an invalid employee_type.")
            try:
                datetime.strptime(record["payment_month"], "%Y-%m")
            except ValueError:
                raise StorageError("payroll_records.json contains an invalid payment_month.")
            salary = record.get("salary")
            if not isinstance(salary, dict):
                raise StorageError("payroll_records.json contains an invalid salary object.")
            for field in salary_fields:
                require_number(salary, field, "payroll_records.json", True)
            for field in ("regular_hours", "working_hours", "overtime_hours"):
                if salary.get(field) is not None:
                    require_number(salary, field, "payroll_records.json", True)
            expected_gross = salary["basic_or_regular_pay"] + salary["overtime_pay"]
            expected_deductions = salary["tax_deduction"] + salary["other_deductions"]
            expected_net = salary["gross_salary"] - salary["total_deductions"]
            if abs(salary["gross_salary"] - expected_gross) > 0.02:
                raise StorageError("Payroll gross salary does not match its components.")
            if abs(salary["total_deductions"] - expected_deductions) > 0.02:
                raise StorageError("Payroll total deductions do not match tax + other deductions.")
            if salary["total_deductions"] > salary["gross_salary"] + 0.01:
                raise StorageError("Payroll deductions cannot exceed gross salary.")
            if abs(salary["net_salary"] - expected_net) > 0.02:
                raise StorageError("Payroll net salary does not match gross - deductions.")
            if salary.get("working_hours") is not None:
                if salary.get("regular_hours") is None:
                    raise StorageError("Part-time payroll is missing regular hours.")
                if salary["overtime_hours"] > salary["working_hours"] + 0.01:
                    raise StorageError("Payroll overtime exceeds total working hours.")
                if abs(salary["working_hours"] - salary["regular_hours"] - salary["overtime_hours"]) > 0.02:
                    raise StorageError("Payroll regular and overtime hours do not add up.")
            record_id = record["record_id"].lower()
            payroll_key = (record["employee_id"].lower(), record["payment_month"])
            if record_id in record_ids:
                raise StorageError("payroll_records.json contains duplicate record IDs.")
            if payroll_key in payroll_keys:
                raise StorageError("payroll_records.json contains duplicate employee/month payroll.")
            record_ids.add(record_id)
            payroll_keys.add(payroll_key)

    def save(self, key):
        if key not in self.files:
            raise StorageError("Unknown storage section.")
        self.validate_all()
        self._write_json(self.files[key], self.data[key])

    def save_all(self):
        # Prepare every new file first. If replacing one file fails, restore
        # the original contents of files already replaced in this operation.
        self.validate_all()
        staged = {}
        originals = {}
        replaced = []
        try:
            for key, path in self.files.items():
                folder = os.path.dirname(os.path.abspath(path))
                with tempfile.NamedTemporaryFile(
                    "w", encoding="utf-8", dir=folder, delete=False
                ) as temporary:
                    json.dump(self.data[key], temporary, indent=4, ensure_ascii=False)
                    temporary.write("\n")
                    staged[key] = temporary.name
                if os.path.exists(path):
                    with open(path, "rb") as old_file:
                        originals[key] = old_file.read()
                else:
                    originals[key] = None

            for key, path in self.files.items():
                os.replace(staged[key], path)
                replaced.append(key)
        except OSError as error:
            for key in reversed(replaced):
                path = self.files[key]
                original = originals.get(key)
                try:
                    if original is None:
                        if os.path.exists(path):
                            os.remove(path)
                    else:
                        folder = os.path.dirname(os.path.abspath(path))
                        with tempfile.NamedTemporaryFile("wb", dir=folder, delete=False) as backup:
                            backup.write(original)
                            backup_path = backup.name
                        os.replace(backup_path, path)
                except OSError:
                    pass
            raise StorageError("Could not save all data files safely: " + str(error))
        finally:
            for temporary_path in staged.values():
                if os.path.exists(temporary_path):
                    os.remove(temporary_path)


# ------------------------- Password Security ----------------

class PasswordHandler:
    @staticmethod
    def hash_password(password):
        salt = secrets.token_bytes(16)
        password_hash = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            AppConfig.PASSWORD_ITERATIONS
        )
        return salt.hex(), password_hash.hex()

    @staticmethod
    def verify_password(password, salt_hex, stored_hash):
        try:
            salt = bytes.fromhex(salt_hex)
            entered_hash = hashlib.pbkdf2_hmac(
                "sha256",
                password.encode("utf-8"),
                salt,
                AppConfig.PASSWORD_ITERATIONS
            ).hex()
            return hmac.compare_digest(entered_hash, stored_hash)
        except (ValueError, TypeError):
            return False


# ------------------------- User Classes ---------------------

class User:
    def __init__(self, full_name, username, email, salt, password_hash,
                 role, status="active"):
        self.__full_name = full_name
        self.__username = username
        self.__email = email
        self.__salt = salt
        self.__password_hash = password_hash
        self.__role = role
        self.__status = status

    @property
    def full_name(self):
        return self.__full_name

    @property
    def username(self):
        return self.__username

    @property
    def email(self):
        return self.__email

    @property
    def role(self):
        return self.__role

    @property
    def status(self):
        return self.__status

    def verify_password(self, password):
        return PasswordHandler.verify_password(
            password, self.__salt, self.__password_hash
        )

    def set_status(self, status):
        if status not in ("active", "inactive"):
            raise ValidationError("Account status must be active or inactive.")
        self.__status = status

    def to_dict(self):
        return {
            "full_name": self.__full_name,
            "username": self.__username,
            "email": self.__email,
            "salt": self.__salt,
            "password_hash": self.__password_hash,
            "role": self.__role,
            "status": self.__status
        }


class Admin(User):
    def __init__(self, *args):
        super().__init__(*args)


class HRStaff(User):
    def __init__(self, *args):
        super().__init__(*args)


# ------------------------- Authentication -------------------

class AuthSystem:
    def __init__(self, file_manager):
        self.files = file_manager
        self.current_user = None

    def _make_user_object(self, record):
        role = record.get("role")
        if role not in ("Admin", "HR Staff"):
            raise StorageError("Invalid user role found in users.json.")
        common = (
            record["full_name"], record["username"], record["email"],
            record["salt"], record["password_hash"], role,
            record.get("status", "active")
        )
        if role == "Admin":
            return Admin(*common)
        return HRStaff(*common)

    def _save_new_account(self, full_name, username, email, password, role, status):
        salt, password_hash = PasswordHandler.hash_password(password)
        record = {
            "full_name": full_name,
            "username": username,
            "email": email,
            "salt": salt,
            "password_hash": password_hash,
            "role": role,
            "status": status
        }
        self.files.data["users"].append(record)
        try:
            self.files.save("users")
        except Exception:
            self.files.data["users"].remove(record)
            raise
        return role

    def create_initial_admin(self, full_name, username, email, password, confirm_password):
        # Called by the first-run terminal setup, not by public registration.
        if any(user.get("role") == "Admin" for user in self.files.data["users"]):
            raise PermissionError("A Super Admin account already exists.")
        full_name = Validator.required(full_name, "Full name")
        username = Validator.username(username)
        email = Validator.email(email)
        password = Validator.password(password)
        if password != confirm_password:
            raise ValidationError("Password and confirm password do not match.")
        for user in self.files.data["users"]:
            if user["username"].lower() == username.lower():
                raise ValidationError("This username is already registered.")
            if user["email"].lower() == email.lower():
                raise ValidationError("This email is already registered.")
        return self._save_new_account(full_name, username, email, password, "Admin", "active")

    def register(self, full_name, username, email, password, confirm_password):
        full_name = Validator.required(full_name, "Full name")
        username = Validator.username(username)
        email = Validator.email(email)
        password = Validator.password(password)
        if password != confirm_password:
            raise ValidationError("Password and confirm password do not match.")
        for user in self.files.data["users"]:
            if user["username"].lower() == username.lower():
                raise ValidationError("This username is already registered.")
            if user["email"].lower() == email.lower():
                raise ValidationError("This email is already registered.")
        # Public signup is always HR Staff and requires Admin activation.
        return self._save_new_account(
            full_name, username, email, password, "HR Staff", "pending"
        )

    def login(self, username_or_email, password):
        value = Validator.required(username_or_email, "Username or email")
        for record in self.files.data["users"]:
            if (record["username"].lower() == value.lower()
                    or record["email"].lower() == value.lower()):
                user = self._make_user_object(record)
                if user.status == "pending":
                    raise AuthenticationError("Your account is awaiting Super Admin approval.")
                if user.status != "active":
                    raise AuthenticationError("This account is inactive. Contact the Admin.")
                if not user.verify_password(password):
                    raise AuthenticationError("Incorrect username/email or password.")
                self.current_user = user
                return user
        raise AuthenticationError("Incorrect username/email or password.")

    def logout(self):
        self.current_user = None

    def require_login(self):
        if self.current_user is None:
            raise AuthenticationError("Please log in before using this feature.")

    def require_admin(self):
        self.require_login()
        if self.current_user.role != "Admin":
            raise PermissionError("Only the Admin can use this feature.")


# ------------------------- Account Management ----------------

class AccountManager:
    def __init__(self, file_manager, auth):
        self.files = file_manager
        self.auth = auth

    def list_accounts(self):
        self.auth.require_admin()
        return [
            {
                "full_name": item["full_name"],
                "username": item["username"],
                "email": item["email"],
                "role": item["role"],
                "status": item.get("status", "active")
            }
            for item in self.files.data["users"]
        ]

    def change_status(self, username, new_status):
        self.auth.require_admin()
        username = Validator.required(username, "Username")
        if new_status not in ("active", "inactive"):
            raise ValidationError("Status must be active or inactive.")

        if username.lower() == self.auth.current_user.username.lower():
            raise PermissionError("You cannot deactivate or change your own account.")

        for record in self.files.data["users"]:
            if record["username"].lower() == username.lower():
                if record["role"] == "Admin":
                    raise PermissionError("Admin accounts cannot be changed here.")
                old_status = record.get("status", "active")
                record["status"] = new_status
                try:
                    self.files.save("users")
                except Exception:
                    record["status"] = old_status
                    raise
                return "Account status updated."
        raise NotFoundError("Account not found.")


# ------------------------- Employee Classes ------------------

class Employee(ABC):
    def __init__(self, employee_id, name, designation, contact):
        self.__employee_id = Validator.employee_id(employee_id)
        self.__name = Validator.required(name, "Employee name")
        self.__designation = Validator.required(designation, "Designation")
        self.__contact = Validator.contact(contact)

    @property
    def employee_id(self):
        return self.__employee_id

    @property
    def name(self):
        return self.__name

    @property
    def designation(self):
        return self.__designation

    @property
    def contact(self):
        return self.__contact

    def update_details(self, name, designation, contact):
        self.__name = Validator.required(name, "Employee name")
        self.__designation = Validator.required(designation, "Designation")
        self.__contact = Validator.contact(contact)

    @abstractmethod
    def calculate_salary(self, **kwargs):
        pass

    @abstractmethod
    def to_dict(self):
        pass


class FullTimeEmployee(Employee):
    def __init__(self, employee_id, name, designation, contact,
                 monthly_basic_salary, overtime_rate):
        super().__init__(employee_id, name, designation, contact)
        self.__monthly_basic_salary = Validator.positive_number(
            monthly_basic_salary, "Monthly basic salary"
        )
        self.__overtime_rate = Validator.positive_number(
            overtime_rate, "Overtime rate", True
        )

    @property
    def monthly_basic_salary(self):
        return self.__monthly_basic_salary

    @property
    def overtime_rate(self):
        return self.__overtime_rate

    def update_pay(self, monthly_basic_salary, overtime_rate):
        self.__monthly_basic_salary = Validator.positive_number(
            monthly_basic_salary, "Monthly basic salary"
        )
        self.__overtime_rate = Validator.positive_number(
            overtime_rate, "Overtime rate", True
        )

    def calculate_salary(self, overtime_hours=0, other_deductions=0, tax_rate=0):
        overtime_hours = Validator.hours(overtime_hours, "Overtime hours")
        other_deductions = Validator.positive_number(
            other_deductions, "Other deductions", True
        )
        tax_rate = Validator.positive_number(tax_rate, "Tax rate", True)
        if tax_rate > 100:
            raise ValidationError("Tax rate cannot be greater than 100 percent.")

        basic_pay = self.monthly_basic_salary
        overtime_pay = overtime_hours * self.overtime_rate
        gross = basic_pay + overtime_pay
        tax = gross * tax_rate / 100
        total_deductions = tax + other_deductions
        if total_deductions > gross:
            raise ValidationError("Total deductions cannot exceed gross salary.")

        return {
            "basic_or_regular_pay": round(basic_pay, 2),
            "regular_hours": None,
            "working_hours": None,
            "overtime_hours": overtime_hours,
            "overtime_pay": round(overtime_pay, 2),
            "gross_salary": round(gross, 2),
            "tax_deduction": round(tax, 2),
            "other_deductions": round(other_deductions, 2),
            "total_deductions": round(total_deductions, 2),
            "net_salary": round(gross - total_deductions, 2)
        }

    def to_dict(self):
        return {
            "employee_id": self.employee_id,
            "name": self.name,
            "designation": self.designation,
            "contact": self.contact,
            "employee_type": "Full-Time",
            "monthly_basic_salary": self.monthly_basic_salary,
            "overtime_rate": self.overtime_rate
        }


class PartTimeEmployee(Employee):
    def __init__(self, employee_id, name, designation, contact,
                 hourly_rate, overtime_multiplier=1.5):
        super().__init__(employee_id, name, designation, contact)
        self.__hourly_rate = Validator.positive_number(hourly_rate, "Hourly rate")
        self.__overtime_multiplier = Validator.positive_number(
            overtime_multiplier, "Overtime multiplier"
        )

    @property
    def hourly_rate(self):
        return self.__hourly_rate

    @property
    def overtime_multiplier(self):
        return self.__overtime_multiplier

    def update_pay(self, hourly_rate, overtime_multiplier=1.5):
        self.__hourly_rate = Validator.positive_number(hourly_rate, "Hourly rate")
        self.__overtime_multiplier = Validator.positive_number(
            overtime_multiplier, "Overtime multiplier"
        )

    def calculate_salary(self, working_hours=0, overtime_hours=0,
                         other_deductions=0, tax_rate=0):
        working_hours = Validator.hours(working_hours, "Total working hours")
        overtime_hours = Validator.hours(overtime_hours, "Overtime hours")
        if overtime_hours > working_hours:
            raise ValidationError("Overtime hours cannot exceed total working hours.")

        other_deductions = Validator.positive_number(
            other_deductions, "Other deductions", True
        )
        tax_rate = Validator.positive_number(tax_rate, "Tax rate", True)
        if tax_rate > 100:
            raise ValidationError("Tax rate cannot be greater than 100 percent.")

        regular_hours = working_hours - overtime_hours
        regular_pay = regular_hours * self.hourly_rate
        overtime_pay = overtime_hours * self.hourly_rate * self.overtime_multiplier
        gross = regular_pay + overtime_pay
        tax = gross * tax_rate / 100
        total_deductions = tax + other_deductions
        if total_deductions > gross:
            raise ValidationError("Total deductions cannot exceed gross salary.")

        return {
            "basic_or_regular_pay": round(regular_pay, 2),
            "regular_hours": round(regular_hours, 2),
            "working_hours": round(working_hours, 2),
            "overtime_hours": round(overtime_hours, 2),
            "overtime_pay": round(overtime_pay, 2),
            "gross_salary": round(gross, 2),
            "tax_deduction": round(tax, 2),
            "other_deductions": round(other_deductions, 2),
            "total_deductions": round(total_deductions, 2),
            "net_salary": round(gross - total_deductions, 2)
        }

    def to_dict(self):
        return {
            "employee_id": self.employee_id,
            "name": self.name,
            "designation": self.designation,
            "contact": self.contact,
            "employee_type": "Part-Time",
            "hourly_rate": self.hourly_rate,
            "overtime_multiplier": self.overtime_multiplier
        }


# ------------------------- Employee Service ------------------

class EmployeeService:
    def __init__(self, file_manager, auth):
        self.files = file_manager
        self.auth = auth

    def _object_from_record(self, record):
        common = (
            record["employee_id"], record["name"], record["designation"],
            record["contact"]
        )
        if record["employee_type"] == "Full-Time":
            return FullTimeEmployee(
                *common, record["monthly_basic_salary"], record["overtime_rate"]
            )
        if record["employee_type"] == "Part-Time":
            return PartTimeEmployee(
                *common, record["hourly_rate"],
                record.get("overtime_multiplier", 1.5)
            )
        raise StorageError("Unknown employee type in employees.json.")

    def all_employees(self):
        self.auth.require_login()
        return [self._object_from_record(item) for item in self.files.data["employees"]]

    def find(self, employee_id):
        self.auth.require_login()
        for record in self.files.data["employees"]:
            if record["employee_id"].lower() == str(employee_id).lower():
                return self._object_from_record(record)
        raise NotFoundError("Employee not found.")

    def add_employee(self, employee):
        self.auth.require_login()
        if not isinstance(employee, Employee):
            raise ValidationError("Invalid employee object.")
        for record in self.files.data["employees"]:
            if record["employee_id"].lower() == employee.employee_id.lower():
                raise ValidationError("This Employee ID already exists.")
        new_record = employee.to_dict()
        self.files.data["employees"].append(new_record)
        try:
            self.files.save("employees")
        except Exception:
            self.files.data["employees"].remove(new_record)
            raise
        return "Employee added successfully."

    def update_employee(self, employee_id, name, designation, contact,
                        pay_value=None, overtime_value=None, overtime_multiplier=1.5):
        self.auth.require_login()
        for index, record in enumerate(self.files.data["employees"]):
            if record["employee_id"].lower() == str(employee_id).lower():
                old_record = dict(record)
                employee = self._object_from_record(record)
                employee.update_details(name, designation, contact)

                if isinstance(employee, FullTimeEmployee):
                    employee.update_pay(pay_value, overtime_value)
                else:
                    employee.update_pay(pay_value, overtime_multiplier)

                self.files.data["employees"][index] = employee.to_dict()
                try:
                    self.files.save("employees")
                except Exception:
                    self.files.data["employees"][index] = old_record
                    raise
                return "Employee updated successfully."
        raise NotFoundError("Employee not found.")

    def delete_employee(self, employee_id):
        self.auth.require_admin()
        for record in self.files.data["employees"]:
            if record["employee_id"].lower() == str(employee_id).lower():
                self.files.data["employees"].remove(record)
                try:
                    self.files.save("employees")
                except Exception:
                    self.files.data["employees"].append(record)
                    raise
                return "Employee deleted. Old payroll history is preserved."
        raise NotFoundError("Employee not found.")


# ------------------------- Payroll and Payslip ----------------

class Payslip:
    def __init__(self, employee_data, payment_month, salary_data):
        self.employee_data = employee_data
        self.payment_month = payment_month
        self.salary_data = salary_data

    def export_pdf(self, file_path=None):
        """Create a basic one-page PDF using only Python standard-library features."""
        if not file_path:
            safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", self.employee_data["employee_id"])
            file_path = os.path.join(
                AppConfig.BASE_DIR,
                "Payslip_" + safe_id + "_" + self.payment_month + ".pdf"
            )

        lines = [
            "PAYSPHERE - EMPLOYEE PAYSLIP",
            "Employee ID: " + str(self.employee_data["employee_id"]),
            "Employee Name: " + str(self.employee_data["name"]),
            "Designation: " + str(self.employee_data["designation"]),
            "Employee Type: " + str(self.employee_data["employee_type"]),
            "Payment Month: " + str(self.payment_month),
        ]
        if self.salary_data.get("working_hours") is not None:
            lines.append("Working Hours: " + str(self.salary_data["working_hours"]))
            lines.append("Regular Hours: " + str(self.salary_data["regular_hours"]))
        lines.extend([
            "Overtime Hours: " + str(self.salary_data["overtime_hours"]),
            "-----------------------------------------------",
            "Basic / Regular Pay: Rs. " + str(self.salary_data["basic_or_regular_pay"]),
            "Overtime Pay: Rs. " + str(self.salary_data["overtime_pay"]),
            "Gross Salary: Rs. " + str(self.salary_data["gross_salary"]),
            "Tax Deduction: Rs. " + str(self.salary_data["tax_deduction"]),
            "Other Deductions: Rs. " + str(self.salary_data["other_deductions"]),
            "Total Deductions: Rs. " + str(self.salary_data["total_deductions"]),
            "NET SALARY: Rs. " + str(self.salary_data["net_salary"])
        ])

        def escape_pdf(value):
            value = str(value).encode("latin-1", "replace").decode("latin-1")
            return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

        commands = ["BT", "/F1 12 Tf", "50 790 Td", "16 TL"]
        for number, line in enumerate(lines):
            if number:
                commands.append("T*")
            commands.append("(" + escape_pdf(line) + ") Tj")
        commands.append("ET")
        stream = "\n".join(commands).encode("latin-1")

        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream"
        ]

        pdf = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for obj_number, obj in enumerate(objects, 1):
            offsets.append(len(pdf))
            pdf.extend(str(obj_number).encode("ascii") + b" 0 obj\n" + obj + b"\nendobj\n")
        xref_offset = len(pdf)
        pdf.extend(b"xref\n0 6\n0000000000 65535 f \n")
        for offset in offsets[1:]:
            pdf.extend(("%010d 00000 n \n" % offset).encode("ascii"))
        pdf.extend(
            b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n"
            + str(xref_offset).encode("ascii") + b"\n%%EOF"
        )

        try:
            with open(file_path, "wb") as output:
                output.write(pdf)
        except OSError as error:
            raise StorageError("Could not export payslip PDF: " + str(error))
        return os.path.abspath(file_path)

    def display(self):
        print("\n" + "=" * 55)
        print("                 PAYSPHERE PAYSLIP")
        print("=" * 55)
        print("Employee ID:       ", self.employee_data["employee_id"])
        print("Employee Name:     ", self.employee_data["name"])
        print("Designation:       ", self.employee_data["designation"])
        print("Employee Type:     ", self.employee_data["employee_type"])
        print("Payment Month:     ", self.payment_month)
        if self.salary_data["working_hours"] is not None:
            print("Working Hours:     ", self.salary_data["working_hours"])
            print("Regular Hours:     ", self.salary_data["regular_hours"])
        print("Overtime Hours:    ", self.salary_data["overtime_hours"])
        print("-" * 55)
        print("Basic / Regular:   Rs.", self.salary_data["basic_or_regular_pay"])
        print("Overtime Pay:      Rs.", self.salary_data["overtime_pay"])
        print("Gross Salary:      Rs.", self.salary_data["gross_salary"])
        print("Tax Deduction:     Rs.", self.salary_data["tax_deduction"])
        print("Other Deductions:  Rs.", self.salary_data["other_deductions"])
        print("Total Deductions:  Rs.", self.salary_data["total_deductions"])
        print("NET SALARY:        Rs.", self.salary_data["net_salary"])
        print("=" * 55)


class Payroll:
    def __init__(self, file_manager, auth, employee_service):
        self.files = file_manager
        self.auth = auth
        self.employee_service = employee_service

    def _prepare(self, employee_id, payment_month, overtime_hours,
                 other_deductions, tax_rate, working_hours=None):
        self.auth.require_login()
        employee = self.employee_service.find(employee_id)
        payment_month = Validator.month(payment_month)

        if isinstance(employee, FullTimeEmployee):
            salary = employee.calculate_salary(
                overtime_hours=overtime_hours,
                other_deductions=other_deductions,
                tax_rate=tax_rate
            )
        else:
            if working_hours is None:
                raise ValidationError("Enter total working hours for this month.")
            salary = employee.calculate_salary(
                working_hours=working_hours,
                overtime_hours=overtime_hours,
                other_deductions=other_deductions,
                tax_rate=tax_rate
            )
        return employee, payment_month, salary

    def calculate_salary(self, employee_id, payment_month, overtime_hours,
                         other_deductions, tax_rate=0, working_hours=None):
        employee, month, salary = self._prepare(
            employee_id, payment_month, overtime_hours, other_deductions,
            tax_rate, working_hours
        )
        print_salary(salary)
        return employee, month, salary

    def generate_payslip(self, employee_id, payment_month, overtime_hours,
                         other_deductions, tax_rate=0, working_hours=None):
        employee, month, salary = self._prepare(
            employee_id, payment_month, overtime_hours, other_deductions,
            tax_rate, working_hours
        )
        payslip = Payslip(employee.to_dict(), month, salary)
        payslip.display()
        return payslip

    def process_payroll(self, employee_id, payment_month, overtime_hours,
                        other_deductions, tax_rate=0, working_hours=None):
        employee, month, salary = self._prepare(
            employee_id, payment_month, overtime_hours, other_deductions,
            tax_rate, working_hours
        )

        for record in self.files.data["payroll"]:
            if (record["employee_id"].lower() == employee.employee_id.lower()
                    and record["payment_month"] == month):
                raise ValidationError(
                    "Payroll has already been processed for this employee and month."
                )

        record = {
            "record_id": "PAY-" + secrets.token_hex(5).upper(),
            "employee_id": employee.employee_id,
            "employee_name": employee.name,
            "designation": employee.designation,
            "employee_type": employee.to_dict()["employee_type"],
            "payment_month": month,
            "processing_date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "salary": salary
        }
        self.files.data["payroll"].append(record)
        try:
            self.files.save("payroll")
        except Exception:
            self.files.data["payroll"].remove(record)
            raise
        print("Payroll processed successfully. Record ID:", record["record_id"])
        return record

    def history(self, employee_id=None, payment_month=None):
        self.auth.require_login()
        records = self.files.data["payroll"]
        if employee_id:
            records = [r for r in records
                       if r["employee_id"].lower() == employee_id.lower()]
        if payment_month:
            payment_month = Validator.month(payment_month)
            records = [r for r in records if r["payment_month"] == payment_month]
        return records

    def monthly_summary(self, payment_month):
        self.auth.require_login()
        payment_month = Validator.month(payment_month)
        records = [r for r in self.files.data["payroll"]
                   if r["payment_month"] == payment_month]

        total_gross = sum(r["salary"]["gross_salary"] for r in records)
        total_tax = sum(r["salary"]["tax_deduction"] for r in records)
        other = sum(r["salary"]["other_deductions"] for r in records)
        total_deductions = sum(r["salary"]["total_deductions"] for r in records)
        net = sum(r["salary"]["net_salary"] for r in records)

        return {
            "payment_month": payment_month,
            "total_employees_paid": len(records),
            "total_gross_salaries": round(total_gross, 2),
            "total_tax_deductions": round(total_tax, 2),
            "total_other_deductions": round(other, 2),
            "total_deductions": round(total_deductions, 2),
            "total_net_salaries": round(net, 2)
        }


def print_salary(salary):
    print("\n--------- Salary Preview (Not Saved) ---------")
    print("Basic / Regular Pay: Rs.", salary["basic_or_regular_pay"])
    print("Overtime Pay:        Rs.", salary["overtime_pay"])
    print("Gross Salary:        Rs.", salary["gross_salary"])
    print("Tax Deduction:       Rs.", salary["tax_deduction"])
    print("Other Deductions:    Rs.", salary["other_deductions"])
    print("Total Deductions:    Rs.", salary["total_deductions"])
    print("Net Salary:          Rs.", salary["net_salary"])
    print("----------------------------------------------")


# ------------------------- Main Application ------------------

class PayrollApp:
    def __init__(self):
        self.files = FileManager()
        self.auth = AuthSystem(self.files)
        self.accounts = AccountManager(self.files, self.auth)
        self.employees = EmployeeService(self.files, self.auth)
        self.payroll = Payroll(self.files, self.auth, self.employees)

    def ask(self, message, secret=False):
        if secret:
            try:
                return getpass(message)
            except Exception:
                return input(message)
        return input(message)

    def ask_number(self, message, allow_zero=True):
        return Validator.positive_number(self.ask(message), message, allow_zero)

    def authentication_menu(self):
        while True:
            print("\n========== PAYSPHERE ==========")
            print("1. Login")
            print("2. Create Account")
            print("3. Exit")
            choice = self.ask("Choose an option: ").strip()

            try:
                if choice == "1":
                    self.login_screen()
                elif choice == "2":
                    self.signup_screen()
                elif choice == "3":
                    print("Thank you for using PaySphere.")
                    break
                else:
                    print("Please select 1, 2 or 3.")
            except (ValidationError, AuthenticationError, PermissionError,
                    NotFoundError, StorageError) as error:
                print("Error:", error)
            except (ValueError, TypeError):
                print("Please enter valid information.")

    def signup_screen(self):
        print("\n---------- CREATE ACCOUNT ----------")
        full_name = self.ask("Full name: ")
        username = self.ask("Username: ")
        email = self.ask("Email: ")
        password = self.ask("Password: ", True)
        confirm = self.ask("Confirm password: ", True)
        role = self.auth.register(full_name, username, email, password, confirm)
        print("Account request submitted. Your role is:", role)
        print("Status: PENDING. The Super Admin must activate your account before login.")

    def login_screen(self):
        print("\n--------------- LOGIN ---------------")
        username = self.ask("Username or email: ")
        password = self.ask("Password: ", True)
        user = self.auth.login(username, password)
        print("\nWelcome,", user.full_name)
        print("Role:", user.role)
        if user.role == "Admin":
            self.admin_dashboard()
        else:
            self.hr_dashboard()

    def show_employees(self):
        employees = self.employees.all_employees()
        if not employees:
            print("No employees found.")
            return
        print("\nID | Name | Designation | Type | Pay Rate")
        print("-" * 75)
        for employee in employees:
            data = employee.to_dict()
            rate = (data.get("monthly_basic_salary") if data["employee_type"] == "Full-Time"
                    else data.get("hourly_rate"))
            print(data["employee_id"], "|", data["name"], "|",
                  data["designation"], "|", data["employee_type"], "|", rate)

    def add_employee_screen(self):
        print("\n1. Full-Time Employee")
        print("2. Part-Time Employee")
        kind = self.ask("Choose employee type: ").strip()
        employee_id = self.ask("Employee ID: ")
        name = self.ask("Name: ")
        designation = self.ask("Designation: ")
        contact = self.ask("Contact: ")

        if kind == "1":
            basic = self.ask("Monthly basic salary: ")
            overtime = self.ask("Overtime rate per hour: ")
            employee = FullTimeEmployee(
                employee_id, name, designation, contact, basic, overtime
            )
        elif kind == "2":
            hourly = self.ask("Hourly rate: ")
            employee = PartTimeEmployee(
                employee_id, name, designation, contact, hourly
            )
        else:
            raise ValidationError("Invalid employee type.")
        print(self.employees.add_employee(employee))

    def search_employee_screen(self):
        employee = self.employees.find(self.ask("Enter Employee ID: "))
        print(json.dumps(employee.to_dict(), indent=4))

    def update_employee_screen(self):
        employee_id = self.ask("Employee ID to update: ")
        employee = self.employees.find(employee_id)
        print("Leave no field blank; enter the updated information.")
        name = self.ask("New name: ")
        designation = self.ask("New designation: ")
        contact = self.ask("New contact: ")
        if isinstance(employee, FullTimeEmployee):
            pay = self.ask("New monthly basic salary: ")
            overtime = self.ask("New overtime rate: ")
            print(self.employees.update_employee(
                employee_id, name, designation, contact, pay, overtime
            ))
        else:
            pay = self.ask("New hourly rate: ")
            multiplier = self.ask("New overtime multiplier (normally 1.5): ")
            print(self.employees.update_employee(
                employee_id, name, designation, contact, pay,
                overtime_multiplier=multiplier
            ))

    def delete_employee_screen(self):
        print(self.employees.delete_employee(self.ask("Employee ID to delete: ")))

    def payroll_inputs(self):
        employee_id = self.ask("Employee ID: ")
        employee = self.employees.find(employee_id)
        month = self.ask("Payment month (YYYY-MM): ")
        overtime = self.ask("Overtime hours: ")
        deductions = self.ask("Other deductions: ")
        tax = self.ask("Tax rate percentage (enter 0 if none): ")
        working = None
        if isinstance(employee, PartTimeEmployee):
            working = self.ask("Total working hours for this month: ")
        return employee_id, month, overtime, deductions, tax, working

    def calculate_screen(self):
        values = self.payroll_inputs()
        self.payroll.calculate_salary(*values[:4], tax_rate=values[4],
                                       working_hours=values[5])

    def payslip_screen(self):
        values = self.payroll_inputs()
        payslip = self.payroll.generate_payslip(
            *values[:4], tax_rate=values[4], working_hours=values[5]
        )
        export_choice = self.ask("Export this payslip as PDF? (y/n): ").strip().lower()
        if export_choice == "y":
            file_path = payslip.export_pdf()
            print("PDF payslip saved at:", file_path)

    def process_screen(self):
        values = self.payroll_inputs()
        answer = self.ask("Confirm and save this payroll? (yes/no): ").lower()
        if answer == "yes":
            self.payroll.process_payroll(
                *values[:4], tax_rate=values[4], working_hours=values[5]
            )
        else:
            print("Payroll was not saved.")

    def history_screen(self):
        print("\n1. View all history")
        print("2. Search by employee ID")
        print("3. Filter by payment month")
        choice = self.ask("Choose: ").strip()
        if choice == "2":
            records = self.payroll.history(employee_id=self.ask("Employee ID: "))
        elif choice == "3":
            records = self.payroll.history(payment_month=self.ask("Month (YYYY-MM): "))
        elif choice == "1":
            records = self.payroll.history()
        else:
            raise ValidationError("Invalid option.")

        if not records:
            print("No payroll records found.")
        for record in records:
            print("\nRecord:", record["record_id"])
            print("Employee:", record["employee_name"], "(" + record["employee_id"] + ")")
            print("Month:", record["payment_month"])
            print("Gross: Rs.", record["salary"]["gross_salary"])
            print("Deductions: Rs.", record["salary"]["total_deductions"])
            print("Net: Rs.", record["salary"]["net_salary"])
            print("Processed:", record["processing_date"])

    def summary_screen(self):
        month = self.ask("Payment month (YYYY-MM): ")
        summary = self.payroll.monthly_summary(month)
        print("\n---------- MONTHLY PAYROLL SUMMARY ----------")
        for key, value in summary.items():
            print(key.replace("_", " ").title() + ":", value)

    def accounts_screen(self):
        self.auth.require_admin()
        accounts = self.accounts.list_accounts()
        if not accounts:
            print("No accounts found.")
        for account in accounts:
            print(
                account["full_name"], "|", account["username"], "|",
                account["email"], "|", account["role"], "|", account["status"]
            )
        print("\n1. Activate HR account")
        print("2. Deactivate HR account")
        print("3. Back")
        choice = self.ask("Choose: ").strip()
        if choice == "1":
            print(self.accounts.change_status(self.ask("Username: "), "active"))
        elif choice == "2":
            print(self.accounts.change_status(self.ask("Username: "), "inactive"))

    def run_action(self, action):
        actions = {
            "1": self.add_employee_screen,
            "2": self.show_employees,
            "3": self.search_employee_screen,
            "4": self.update_employee_screen,
            "5": self.delete_employee_screen,
            "6": self.calculate_screen,
            "7": self.payslip_screen,
            "8": self.process_screen,
            "9": self.history_screen,
            "10": self.summary_screen,
            "11": self.accounts_screen
        }
        if action not in actions:
            raise ValidationError("Invalid menu option.")

        # Check permissions in the application layer too.
        if action == "5":
            self.auth.require_admin()
        if action == "11":
            self.auth.require_admin()
        self.auth.require_login()
        actions[action]()

    def admin_dashboard(self):
        while self.auth.current_user:
            print("\n========== ADMIN DASHBOARD ==========")
            print("Logged in:", self.auth.current_user.full_name, "(Admin)")
            print("1. Add Employee")
            print("2. View All Employees")
            print("3. Search Employee")
            print("4. Update Employee")
            print("5. Delete Employee")
            print("6. Calculate Salary")
            print("7. Generate Payslip")
            print("8. Process Payroll")
            print("9. View / Search Payroll History")
            print("10. Monthly Payroll Summary")
            print("11. Manage User Accounts")
            print("12. Logout")
            choice = self.ask("Choose an option: ").strip()
            if choice == "12":
                self.auth.logout()
                print("You have been logged out.")
                break
            try:
                self.run_action(choice)
            except (ValidationError, AuthenticationError, PermissionError,
                    NotFoundError, StorageError) as error:
                print("Error:", error)
            except (ValueError, TypeError):
                print("Please enter valid information.")

    def hr_dashboard(self):
        while self.auth.current_user:
            print("\n========== HR / PAYROLL DASHBOARD ==========")
            print("Logged in:", self.auth.current_user.full_name, "(HR Staff)")
            print("1. Add Employee")
            print("2. View All Employees")
            print("3. Search Employee")
            print("4. Update Employee")
            print("5. Calculate Salary")
            print("6. Generate Payslip")
            print("7. Process Payroll")
            print("8. View / Search Payroll History")
            print("9. Monthly Payroll Summary")
            print("10. Logout")
            choice = self.ask("Choose an option: ").strip()

            if choice == "10":
                self.auth.logout()
                print("You have been logged out.")
                break

            # Map HR menu options to the shared actions.
            mapping = {
                "1": "1", "2": "2", "3": "3", "4": "4",
                "5": "6", "6": "7", "7": "8", "8": "9", "9": "10"
            }
            try:
                if choice not in mapping:
                    raise ValidationError("Invalid menu option.")
                self.run_action(mapping[choice])
            except (ValidationError, AuthenticationError, PermissionError,
                    NotFoundError, StorageError) as error:
                print("Error:", error)
            except (ValueError, TypeError):
                print("Please enter valid information.")

    def setup_initial_admin(self):
        has_admin = any(
            user.get("role") == "Admin" for user in self.files.data["users"]
        )
        if has_admin:
            return
        print("\\n========== INITIAL SUPER ADMIN SETUP ==========")
        print("No Super Admin exists. Create the Admin account from this terminal.")
        full_name = self.ask("Admin full name: ")
        username = self.ask("Admin username: ")
        email = self.ask("Admin email: ")
        password = self.ask("Admin password: ", True)
        confirm = self.ask("Confirm password: ", True)
        self.auth.create_initial_admin(
            full_name, username, email, password, confirm
        )
        print("Super Admin account created successfully.")

    def start(self):
        print("Welcome to " + AppConfig.APP_NAME)
        self.setup_initial_admin()
        self.authentication_menu()


# ------------------------- Program Start ---------------------

if __name__ == "__main__":
    try:
        app = PayrollApp()
        app.start()
    except StorageError as error:
        print("\nStorage problem:", error)
        print("PaySphere stopped to protect your existing data.")
    except KeyboardInterrupt:
        print("\nProgram closed.")
