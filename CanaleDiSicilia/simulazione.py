from pathlib import Path
import time

import numpy as np
import pandas as pd
import xarray as xr

from py_wake.wind_farm_models import PropagateDownwind
from py_wake.deficit_models.gaussian import TurboGaussianDeficit
from py_wake.superposition_models import SquaredSum
from py_wake.rotor_avg_models import RotorCenter, CGIRotorAvg

from ReadSitesPlot import crea_layout
from VentoSite import crea_site_parco
from TurbinaIEA15MW import crea_turbina_IEA_15MW

Cartella_risultati = Path(__file__).resolve().parent / "Simulazione_output"
n_settori = 12
ti = 0.08

def simula(parchi, riferimento, nome):
    # parchi: lista di id dei parchi presenti nello scenario
    # riferimento: id del sito meteorologico di riferimento
    # nome: nome dello scenario (usato per i file di output)
    
    inizio = time.time()
    # Coordinate di tutte le turbine dello scenario, con id del parco e della turbina
    xs, ys, ids, idt = [], [], [], []
    for p in parchi:
        _, _, xp, yp, _, _, _ = crea_layout(p)
        xp = np.asarray(xp, dtype=float).reshape(-1)
        yp = np.asarray(yp, dtype=float).reshape(-1)
        
        xs.append(xp)
        ys.append(yp)
        ids.append(np.full(len(xp), p))
        idt.append(np.arange(len(xp)))

    x, y = np.concatenate(xs), np.concatenate(ys)
    id_parco, id_turbina = np.concatenate(ids), np.concatenate(idt)

    # modello
    turbina = crea_turbina_IEA_15MW()
    site = crea_site_parco(riferimento, n_settori=n_settori, ti=ti)[0]
    modello = PropagateDownwind(
        site=site,
        windTurbines=turbina,
        wake_deficitModel=TurboGaussianDeficit(),
        superpositionModel=SquaredSum(),    
        rotorAvgModel=RotorCenter(),
        turbulenceModel=None,
        deflectionModel=None,
    )

    # Simulazione
    risultato = modello(x, y, verbose=False)
    fine = time.time()
    print(f"Simulazione {nome} completata in {fine - inizio:.0f} s")

    # Salvataggio dei risultati
    ds = crea_dataset(risultato, modello, turbina, id_parco, id_turbina, riferimento, nome)
    ds.to_netcdf(Cartella_risultati / f"{nome}.nc")
    esporta_excel(nome)
    print(f"salvataggio {nome} completata in {time.time() - fine:.0f} s")
    
def crea_dataset(risultato, modello, turbina, id_parco, id_turbina, riferimento, nome):
    """Dati del run: AEP lorda/netta [GWh] per turbina e direzione, per turbina e velocità,
    per parco, direzione e velocità; più probabilità del sito, curve della turbina e parametri."""
    coord = dict(id_parco=("wt", id_parco), id_turbina=("wt", id_turbina))
    aep_lorda = risultato.aep(with_wake_loss=False).assign_coords(**coord)       # (wt, wd, ws)
    aep_netta = risultato.aep(with_wake_loss=True).assign_coords(**coord)
    ws = risultato.ws.values
    d = modello.wake_deficitModel

    ds = xr.Dataset({
        "aep_lorda_wd": aep_lorda.sum("ws"),
        "aep_netta_wd": aep_netta.sum("ws"),
        "aep_lorda_ws": aep_lorda.sum("wd"),
        "aep_netta_ws": aep_netta.sum("wd"),

        "aep_lorda_parco": aep_lorda.groupby("id_parco").sum("wt").rename(id_parco="parco"),
        "aep_netta_parco": aep_netta.groupby("id_parco").sum("wt").rename(id_parco="parco"),
        "P": risultato.P,
        "potenza_W": ("ws", turbina.power(ws)),
        "x": ("wt", risultato.x.values),
        "y": ("wt", risultato.y.values),
    })
    ds.attrs = dict(
        scenario=nome,
        id_reference=int(riferimento),
        parchi=",".join(map(str, np.unique(id_parco))),
        TI=ti,
        n_settori=n_settori,
        wake_deficitModel=type(d).__name__,
        superpositionModel=type(modello.superpositionModel).__name__,
        rotorAvgModel=type(d.rotorAvgModel).__name__,
        punti_rotore=len(d.rotorAvgModel.nodes_x),
        groundModel=type(getattr(d, "groundModel", None)).__name__,
        turbulenceModel=type(modello.turbulenceModel).__name__,
        deflectionModel=type(modello.deflectionModel).__name__,
        turbina=turbina.name(),
        diametro_m=float(turbina.diameter()),
        altezza_mozzo_m=float(turbina.hub_height()),
    )
    return ds

def esporta_excel(nome):
    ds = xr.load_dataset(Cartella_risultati / f"{nome}.nc")
    t = pd.DataFrame({
        "id_parco": ds.id_parco.values,
        "id_turbina": ds.id_turbina.values,
        "x_m": ds.x.values,
        "y_m": ds.y.values,
        "AEP_lorda_GWh": ds.aep_lorda_wd.sum("wd").values,
        "AEP_netta_GWh": ds.aep_netta_wd.sum("wd").values,
    })
    t["Perdita_AEP_GWh"] = t["AEP_lorda_GWh"] - t["AEP_netta_GWh"]
    t["Perdita_AEP_pct"] = 100 * t["Perdita_AEP_GWh"] / t["AEP_lorda_GWh"]

    # Per parco: somme (GWh) e distribuzione della perdita tra le turbine del parco
    stat = dict(
        n_turbine=("id_turbina", "count"),
        AEP_lorda_GWh=("AEP_lorda_GWh", "sum"),
        AEP_netta_GWh=("AEP_netta_GWh", "sum"),
        Perdita_AEP_GWh=("Perdita_AEP_GWh", "sum"),
        Perdita_turbina_media_pct=("Perdita_AEP_pct", "mean"),
        Perdita_turbina_min_pct=("Perdita_AEP_pct", "min"),
        Perdita_turbina_max_pct=("Perdita_AEP_pct", "max"),
    )
    p = t.groupby("id_parco").agg(**stat)
    p.loc["TOTALE"] = t.assign(tot="TOTALE").groupby("tot").agg(**stat).iloc[0]
    p["n_turbine"] = p["n_turbine"].astype(int)
    p["Perdita_AEP_pct"] = 100 * p["Perdita_AEP_GWh"] / p["AEP_lorda_GWh"]
    p = p.rename_axis("id_parco").reset_index()

    with pd.ExcelWriter(Cartella_risultati / f"{nome}_riepilogo.xlsx") as w:
        t.to_excel(w, sheet_name="Turbine", index=False)
        p.to_excel(w, sheet_name="Parchi", index=False)
        pd.DataFrame(list(ds.attrs.items()), columns=["parametro", "valore"]).to_excel(
            w, sheet_name="Parametri", index=False)

if __name__ == "__main__":

    C1  = [21, 26, 27, 35, 42, 67, 71, 79, 109, 110, 111, 112, 115, 118]
    C1A = [p for p in C1 if p != 71]
    C1B = [p for p in C1 if p != 35]
    C2  = [19, 41, 82, 96, 106, 108, 123]

    # Simulazioni stand alone (21 simulazioni)
    for p in C1:
        simula([p], 67, f"standalone_{p}")
    for p in C2:
        simula([p], 96, f"standalone_{p}")

    # # Simulazioni regional (2 simulazioni)
    # simula(C1A+C2, , "regional_A")
    # simula(C1B+C2, , "regional_B")

    # Simulazioni cluster (3 simulazioni)
    simula(C1A, 67, "C1A")
    simula(C1B, 67, "C1B")
    simula(C2, 96, "C2")

    # Simulazioni leave one out
    for p in C1A:
        simula([q for q in C1A if q != p], 67, f"C1A_senza_{p}")
    for p in C1B:
        if p == 71:
            continue   # uguale a C1A_senza_35
        simula([q for q in C1B if q != p], 67, f"C1B_senza_{p}")
    for p in C2:
        simula([q for q in C2 if q != p], 96, f"C2_senza_{p}")
                              