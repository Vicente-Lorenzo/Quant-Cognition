# Build of the defence slides and of their speaker notes
# latexmk builds both PDFs, the slides first because the notes show their pages;
# latexmk -pvc Presentation.tex rebuilds the slides on every save
$pdf_mode = 1;
$pdflatex = 'pdflatex -interaction=nonstopmode -file-line-error -synctex=1 %O %S';
$pdf_previewer = '"" "C:/Users/Admin/AppData/Local/SumatraPDF/SumatraPDF.exe" -reuse-instance %O %S';
$pdf_update_method = 0;
@default_files = ('Presentation.tex', 'Notes.tex');