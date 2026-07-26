import uuid

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.files.storage import default_storage
from django.shortcuts import redirect, render
from django.urls import reverse

from .forms import ExcelImportForm
from .importers import TemplateStructureError, commit_preview, parse_workbook

SESSION_KEY = "tracker_import_file_path"


@staff_member_required
def import_excel_view(request):
    """Step 1: upload the file, parse it, and show a preview (nothing is saved yet)."""
    preview = None
    structure_error = None

    if request.method == "POST":
        form = ExcelImportForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded = form.cleaned_data["file"]

            # Save to a temp location so the confirm step can re-parse it
            # without asking faculty to re-upload.
            temp_name = f"tmp_imports/{uuid.uuid4()}.xlsx"
            saved_path = default_storage.save(temp_name, uploaded)

            try:
                with default_storage.open(saved_path, "rb") as f:
                    preview = parse_workbook(f)
                request.session[SESSION_KEY] = saved_path
            except TemplateStructureError as exc:
                structure_error = str(exc)
                default_storage.delete(saved_path)
    else:
        form = ExcelImportForm()

    return render(request, "admin/tracker/import_excel.html", {
        "form": form,
        "preview": preview,
        "structure_error": structure_error,
        "title": "Import from T&P Excel",
    })


@staff_member_required
def import_excel_confirm_view(request):
    """Step 2: re-parse the temp file saved in step 1 and actually write to the DB."""
    if request.method != "POST":
        return redirect(reverse("admin:tracker_import_excel"))

    saved_path = request.session.get(SESSION_KEY)
    if not saved_path or not default_storage.exists(saved_path):
        messages.error(request, "Your upload session expired. Please upload the file again.")
        return redirect(reverse("admin:tracker_import_excel"))

    try:
        with default_storage.open(saved_path, "rb") as f:
            preview = parse_workbook(f)

        if preview.has_errors:
            messages.error(request, "The file still has errors - please fix them and re-upload before confirming.")
            return redirect(reverse("admin:tracker_import_excel"))

        counts = commit_preview(preview)
        messages.success(
            request,
            f"Import complete: {counts['students']} students, "
            f"{counts['placements']} placements, {counts['internships']} internships saved."
        )
    finally:
        default_storage.delete(saved_path)
        request.session.pop(SESSION_KEY, None)

    return redirect(reverse("admin:index"))