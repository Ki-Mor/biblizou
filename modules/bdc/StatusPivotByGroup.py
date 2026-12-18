# -*- coding: utf-8 -*-
"""
Auteur : François Botcazou
Nom : StatusPivotByGroup.py
Groupe : bdc
Description : Crée une table pivot par groupe taxonomique (champ groupe, repli
              « Non classé ») : en lignes cdnom, nom latin, nom vernaculaire ;
              en colonnes statusTypeGroup - statusTypeName ; en valeur statusCode.
              Utilise la table status_joined_taxref du GeoPackage.
"""

import re
from urllib.parse import quote

from qgis.core import (
    QgsVectorLayer,
    QgsMessageLog,
    Qgis
)

from ..base.LayerUtils import LayerUtils

GROUP_FIELD = "groupe"
UNCLASSIFIED = "Non classé"

def _sanitize_layer_name(name):
    """Retourne un nom de couche sans caractères problématiques."""
    return re.sub(r"[^\w]", "_", str(name)).strip("_") or "Statuts"


def _get_vernacular_field(fields):
    """Retourne le nom du champ vernaculaire (nom_vern via API, ou colonnes TaxRef)."""
    for cand in (
            "nom_vern", "vernacularName1", "nomVern", "taxref_vernacularName1",
            "taxref_nomVern"):
        if fields.indexOf(cand) != -1:
            return cand
    return "scientificName"

def _collect_groups(layer: QgsVectorLayer) -> dict:
    """Regroupe les statuts par groupe taxonomique (champ groupe).
    Renvoie {groupe: {(statusTypeGroup, statusTypeName), ...}}."""
    groups = {}
    for feat in layer.getFeatures():
        grp = str(feat[GROUP_FIELD] or "").strip() or UNCLASSIFIED
        stg = str(feat["statusTypeGroup"] or "").strip()
        stn = str(feat["statusTypeName"] or "").strip()
        if not stg or not stn:
            continue
        groups.setdefault(grp, set()).add((stg, stn))
    return groups

def _build_source_columns(sources: list) -> str:
    """Une colonne 0/1 par couche source, pour l'espèce s.cd_ref."""
    parts = []
    for src in sources:
        lit = src.replace("'", "''")
        name = src.replace('"', '""')
        parts.append(
            ", EXISTS (SELECT 1 FROM prov WHERE prov.cd_ref = s.cd_ref "
            f"AND prov.couche_source = '{lit}') AS \"{name}\"")
    prov_cte, src_cols = "", ""
    if sources and sources_id and taxref_id:
        prov_cte = (
            ", prov AS (SELECT COALESCE(NULLIF(x.referenceId, ''), "
            "CAST(p.cd_nom AS TEXT)) AS cd_ref, p.couche_source "
            f'FROM "{sources_id}" p '
            f'LEFT JOIN "{taxref_id}" x '
            "ON CAST(x.id AS TEXT) = CAST(p.cd_nom AS TEXT))")
        src_cols = _build_source_columns(sources)
    return "".join(parts)

def _build_sql_query(group_name: str, type_names: set, vern_fld: str,
                     layer_id: str, has_patri: bool = False,
                     sources: list = None, sources_id: str = "",
                     taxref_id: str = "") -> str:
    """Construire la requête SQL pivot d'un groupe taxonomique."""
    case_parts = []
    for stg, stn in sorted(type_names):
        alias = f"{stg} - {stn}".replace('"', '""')
        stg_esc = stg.replace("'", "''")
        stn_esc = stn.replace("'", "''")
        case_parts.append(
            f"GROUP_CONCAT(CASE WHEN t.statusTypeGroup = '{stg_esc}' "
            f"AND t.statusTypeName = '{stn_esc}' "
            f"THEN t.statusCode || COALESCE(' (' || t.remarque || ')', '') END, ' ; ') "
            f'AS "{alias}"'
        )
    cols = ", ".join(case_parts)
    safe_vern = vern_fld.replace('"', '""')
    if group_name == UNCLASSIFIED:
        where = f"COALESCE(TRIM({GROUP_FIELD}), '') = ''"
    else:
        group_esc = group_name.replace("'", "''")
        where = f"TRIM({GROUP_FIELD}) = '{group_esc}'"
    patri_species = ", MAX(patri) AS patri" if has_patri else ""
    patri_sql = "s.patri AS patri, " if has_patri else ""

    prov_cte, src_cols = "", ""
    if sources and sources_id and taxref_id:
        prov_cte = (
            ", prov AS (SELECT COALESCE(NULLIF(x.referenceId, ''), "
            "CAST(p.cd_nom AS TEXT)) AS cd_ref, p.couche_source "
            f'FROM "{sources_id}" p '
            f'LEFT JOIN "{taxref_id}" x '
            "ON CAST(x.id AS TEXT) = CAST(p.cd_nom AS TEXT))")
        src_cols = _build_source_columns(sources)

    return (
        'WITH species AS ('
        'SELECT cd_ref, '
        'COALESCE(MAX(CASE WHEN cdnom = cd_ref THEN scientificName END), '
        'MAX(scientificName)) AS nom_latin, '
        f'MAX("{safe_vern}") AS nom_vernaculaire{patri_species} '
        f'FROM "{layer_id}" WHERE {where} GROUP BY cd_ref), '
        'statuts AS ('
        'SELECT DISTINCT cd_ref, statusTypeGroup, statusTypeName, statusCode, '
        "NULLIF(TRIM(statusRemarks), '') AS remarque "
        f'FROM "{layer_id}" WHERE {where}){prov_cte} '
        f'SELECT s.cd_ref, s.nom_latin, s.nom_vernaculaire, {patri_sql}{cols}{src_cols} '
        'FROM species s LEFT JOIN statuts t ON t.cd_ref = s.cd_ref '
        'GROUP BY s.cd_ref '
        'ORDER BY s.nom_latin'
    )

def _build_pivot_layer(group_name: str, type_names: set, vern_fld: str,
                       layer_id: str, has_patri: bool = False,
                       sources: list = None, sources_id: str = "",
                       taxref_id: str = "") -> QgsVectorLayer:
    """Construit la couche virtuelle pivot d'un groupe de statuts."""
    query = _build_sql_query(group_name, type_names, vern_fld, layer_id,
                             has_patri, sources, sources_id, taxref_id)
    return QgsVectorLayer(f"?query={quote(query)}",
                          f"Statuts_Pivot_{_sanitize_layer_name(group_name)}",
                          "virtual")


def run(gpkg_path: str, layer_name: str,
        log_callback=None) -> tuple:
    """
    Charge la couche layer_name depuis gpkg_path.
    Crée une couche virtuelle pivot par statusTypeGroup et l'ajoute au projet.
        Args:
                gpkg_path: chemin vers biblizou.gpkg
                layer_name: layer obtenue via le worker
                log_callback: optional (message)
    Returns:
        (success: bool, message: str)
    """

    def log(msg):
        full = f"[StatusPivotByGroup]: {msg}"
        if log_callback:
            log_callback(full)
        else:
            QgsMessageLog.logMessage(full, "Biblizou", Qgis.Info)

    # Charger layer_name depuis le gpkg
    layer_status = LayerUtils.load_from_gpkg(gpkg_path, layer_name)
    if layer_status is None:
        return False, f"Avertissement : aucune couche {layer_name} trouvée dans le GeoPackage."

    # Ajouter au projet pour que la couche virtuelle puisse référencer la table par id
    LayerUtils.replace_layer_in_project(layer_status)

    vern_fld = _get_vernacular_field(layer_status.fields())
    has_patri = layer_status.fields().indexOf("patri") != -1

    for needed in (GROUP_FIELD, "cd_ref"):
        if layer_status.fields().indexOf(needed) == -1:
            return False, (f"Champ {needed} absent de {layer_name} "
                           "(jointure TaxRef manquante ?).")

    groups_types = _collect_groups(layer_status)
    if not groups_types:
        return False, "Aucun statut exploitable dans la table."

    src_layer = LayerUtils.load_from_gpkg(gpkg_path, "data_taxref_sources")
    taxref_layer = LayerUtils.load_from_gpkg(gpkg_path, "data_taxref")
    sources, src_id, taxref_id = [], "", ""
    if src_layer is not None and taxref_layer is not None:
        LayerUtils.replace_layer_in_project(src_layer)
        LayerUtils.replace_layer_in_project(taxref_layer)
        sources = sorted({f["couche_source"] for f in src_layer.getFeatures()})
        src_id, taxref_id = src_layer.id(), taxref_layer.id()

    created = 0

    for group_name, type_names in groups_types.items():
        vlayer = _build_pivot_layer(group_name, type_names, vern_fld,
                                    layer_status.id(), has_patri,
                                    sources, src_id, taxref_id)

        if not vlayer.isValid():
            log(f"StatutsPivot : requête pivot invalide pour le groupe '{group_name}'")
            continue

        success, err_msg = LayerUtils.save_to_gpkg(vlayer, gpkg_path)
        if not success:
            return False, f"Erreur sauvegarde GPKG : {err_msg}"

        # Remplacement dans le projet par la couche enregistrée dans le GPKG
        layer_pivot = LayerUtils.load_from_gpkg(gpkg_path, vlayer.name())
        if layer_pivot is None:
            log(f"StatutsPivot : table {vlayer.name()} introuvable dans le GPKG après sauvegarde")
            continue

        if not LayerUtils.replace_layer_in_project(layer_pivot):
            log(f"StatusPivot : impossible d'ajouter la couche {layer_pivot.name()} au projet")
            continue
        created += 1
        log(f"Pivot créé : {layer_pivot.name()}")

    if created == 0:
        return False, "Aucune couche pivot n'a pu être créée."
    return True, f"{created} table(s) pivot créée(s) par groupe taxonomique."
