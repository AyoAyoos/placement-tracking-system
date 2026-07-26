from django.contrib import admin
from django.urls import path

from .models import Company, Student, Placement, Internship
from . import views_admin


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ('name', 'city', 'domain')
    search_fields = ('name', 'domain')
    list_filter = ('city',)


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ('enrollment_no', 'full_name', 'class_division', 'batch', 'department')
    search_fields = ('enrollment_no', 'roll_no', 'full_name', 'email')
    list_filter = ('batch', 'class_division', 'department')


@admin.register(Placement)
class PlacementAdmin(admin.ModelAdmin):
    list_display = ('student', 'company', 'ctc_lpa', 'role', 'month_of_offer')
    search_fields = ('student__full_name', 'student__enrollment_no', 'company__name')
    list_filter = ('company__name', 'month_of_offer')
    autocomplete_fields = ('student', 'company')


@admin.register(Internship)
class InternshipAdmin(admin.ModelAdmin):
    list_display = ('student', 'company', 'duration_months', 'mode', 'is_paid', 'stipend_amount', 'source')
    search_fields = ('student__full_name', 'student__enrollment_no', 'company__name')
    list_filter = ('mode', 'source', 'company__name', 'is_paid')
    autocomplete_fields = ('student', 'company')


# autocomplete_fields above needs each referenced model's admin to define search_fields,
# which Student and Company already do.


# --- Wire in the custom "Import from Excel" pages under /admin/ ---
# Extending admin.site.get_urls() this way is a standard, minimal-footprint
# pattern for adding non-model views into Django Admin without a custom
# AdminSite subclass.
_original_get_urls = admin.site.get_urls


def _get_urls():
    custom_urls = [
        path('import-excel/', views_admin.import_excel_view, name='tracker_import_excel'),
        path('import-excel/confirm/', views_admin.import_excel_confirm_view, name='tracker_import_excel_confirm'),
    ]
    return custom_urls + _original_get_urls()


admin.site.get_urls = _get_urls