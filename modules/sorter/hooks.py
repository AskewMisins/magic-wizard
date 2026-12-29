
def after(app):
    app.note(f"Put movies and shows in '{app.env['DIR_DROP']}'. Name the file or folder after the movie, with the year if you know it "
             "('Grease 1978.mkv'), and episodes with their number ('Some Show S01E02.mkv'). What it can't recognise stays there, "
             "and the file 'What needs you.txt' says why.")
