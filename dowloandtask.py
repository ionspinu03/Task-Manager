import pandas as pd


def dowload_sheet():
    gsheetid = "1bn5V_4h7ZXci8ZFU-Ox3nQrnoLln58xv-BTjhFfAc20"
    sheet_name = "Work_log"

    gsheet_url = f"https://docs.google.com/spreadsheets/d/{gsheetid}/gviz/tq?tqx=out:csv&sheet={sheet_name}"
    df = pd.read_csv(gsheet_url,
                     dtype={'Column8': str, 'Column21': int, 'Column22': str, 'Column23': float, 'Column34': object},
                     low_memory=False)

    selected_columns = ["Unnamed: 0", "Nume agent", "Locatia", "LABEL", "Unnamed: 8", "CABINET\nEGM", "SUMAR",
                        "PROGRESS"]
    df_selected = df[selected_columns].copy()  # Facem o copie a DataFrame-ului pentru a evita avertismentul

    # Redenumim coloanele
    df_selected.rename(columns={
        "SUMAR": "Problema",  # Redenumirea 'SUMAR' în 'Problema'
        "CABINET\nEGM": "Tipul de Cabinet",  # Redenumirea 'CABINET\nEGM' în 'Tipul de Cabinet'
        "Unnamed: 8": "Seria EGM",  # Redenumirea 'SERIE\nECHIPAMENT' în 'Seria EGM'
        "Unnamed: 1": "Data"  # Redenumirea 'Unnamed: 1' în 'Data'
    }, inplace=True)

    df_selected["Seria EGM"] = pd.to_numeric(df_selected["Seria EGM"], errors='coerce').fillna(0).astype(
        int)

    # Adăugăm o coloană de indexare care începe de la 2
    start_index = 20148
    df_selected.insert(0, 'Nr task', range(start_index, start_index + len(df_selected)))

    return df_selected


def refresh_tasks():
    # Descarcă datele curente din Google Sheet
    df_new_tasks = dowload_sheet()

    try:
        # Încearcă să încarce fișierul JSON existent
        existing_df = pd.read_json("./task.json", orient="records", lines=True)



        # Dacă coloanele nu sunt redenumite corect în fișierul JSON, le redenumim
        if 'LABEL' in existing_df.columns and 'CABINET\nEGM' in existing_df.columns:
            existing_df.rename(columns={
                "LABEL": "Problema",
                "CABINET\nEGM": "Tipul de Cabinet"
            }, inplace=True)

        # Actualizăm cheile de comparare pentru coloanele redenumite
        merge_keys = ['Nume agent', 'Locatia', 'Problema', 'Tipul de Cabinet', 'Seria EGM', 'Problema']

        # Verificăm ce rânduri NU sunt deja în fișierul existent (după combinația cheie de coloane)
        new_data = df_new_tasks.loc[~df_new_tasks.set_index(merge_keys).index.isin(
            existing_df.set_index(merge_keys).index
        )]

        if not new_data.empty:
            # Dacă sunt taskuri noi, le adăugăm la fișierul existent
            updated_df = pd.concat([existing_df, new_data], ignore_index=True)
            updated_df.to_json("./task.json", orient="records", lines=True)
            print(f"{len(new_data)} taskuri noi au fost adăugate.")
        else:
            print("Nu sunt taskuri noi.")

    except FileNotFoundError:
        # Dacă fișierul nu există, îl creăm cu toate datele
        df_new_tasks.to_json("./task.json", orient="records", lines=True)
        print("Fisierul Task este creat.")


refresh_tasks()
