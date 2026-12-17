from pathlib import Path
from django import forms
from django.conf import settings

SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx"}


class DocumentUploadForm(forms.Form):
    file = forms.FileField()

    def clean_file(self):
        uploaded_file = self.cleaned_data["file"]
        ext = Path(uploaded_file.name).suffix.lower()

        if ext not in SUPPORTED_EXTENSIONS:
            supported_list = ", ".join(sorted(SUPPORTED_EXTENSIONS))
            raise forms.ValidationError(
                f"Unsupported file type '{ext or 'unknown'}'. "
                f"Please upload one of: {supported_list}."
            )

        max_bytes = getattr(settings, "MAX_UPLOAD_SIZE_MB", 10) * 1024 * 1024
        if uploaded_file.size == 0:
            raise forms.ValidationError("The uploaded file is empty.")
        if uploaded_file.size > max_bytes:
            raise forms.ValidationError(
                f"File is too large ({uploaded_file.size / (1024 * 1024):.1f} MB). "
                f"Maximum allowed size is {getattr(settings, 'MAX_UPLOAD_SIZE_MB', 10)} MB."
            )

        return uploaded_file
