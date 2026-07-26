from django import forms


class ExcelImportForm(forms.Form):
    file = forms.FileField(
        label="T&P Excel file",
        help_text="Upload the filled-in T&P Excel template (.xlsx only).",
    )

    def clean_file(self):
        uploaded = self.cleaned_data["file"]
        if not uploaded.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("Please upload a .xlsx file (not .xls or .csv).")
        return uploaded