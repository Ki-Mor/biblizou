# -*- coding: utf-8 -*-
"""
Auteur : François Botcazou
Nom : LayerUtils.py
Groupe : base
Description : Classe utilitaire centralisant la gestion, la validation, le chargement,
              la création de GeoPackage et la substitution des couches vectorielles au sein de QGIS.
"""

import os

from qgis.core import (
    QgsProject,
    QgsVectorLayer,
    QgsProviderRegistry,
    QgsVectorFileWriter,
    QgsFeature,
    QgsField
)
from qgis.PyQt.QtCore import QMetaType

class LayerUtils:

    @staticmethod
    def get_layer(name: str) -> QgsVectorLayer | None:
        """Retourne la première instance de couche correspondant au nom exact, ou None."""
        layers = QgsProject.instance().mapLayersByName(name)
        return layers[0] if layers else None

    @staticmethod
    def layer_is_ready(name: str) -> bool:
        """Vérifie si la couche existe, est valide et contient des entités."""
        layer = LayerUtils.get_layer(name)
        if layer is None or not layer.isValid():
            return False
        return layer.featureCount() > 0

    @staticmethod
    def replace_layer(layer: QgsVectorLayer) -> bool:
        """Supprime de manière atomique l'ancienne version d'une couche par son nom et ajoute la nouvelle."""
        if not layer or not layer.isValid():
            return False

        project = QgsProject.instance()
        old_layer = LayerUtils.get_layer(layer.name())
        if old_layer:
            project.removeMapLayer(old_layer.id())

        project.addMapLayer(layer)
        return True

    @staticmethod
    def load_from_gpkg(gpkg_path: str, name: str) -> QgsVectorLayer | None:
        """Charge une couche vectorielle spécifique depuis un fichier GeoPackage."""
        if not os.path.exists(gpkg_path):
            return None

        source = f"{gpkg_path}|layername={name}"
        layer = QgsVectorLayer(source, name, "ogr")
        return layer if layer.isValid() else None

    @staticmethod
    def replace_layer_in_project(layer) -> bool:
        """Remplace et écrase une couche dans un projet."""
        if layer is None or not layer.isValid():
            return False
        for ex in QgsProject.instance().mapLayersByName(layer.name()):
            if ex.id() != layer.id():
                QgsProject.instance().removeMapLayer(ex.id())
        if QgsProject.instance().mapLayer(layer.id()) is None:
            QgsProject.instance().addMapLayer(layer)
        return True

    @staticmethod
    def create_empty_gpkg(gpkg_path: str) -> bool:
        """Crée physiquement un fichier GeoPackage vide s'il n'existe pas déjà."""
        if os.path.exists(gpkg_path):
            return True

        options = {}
        err = QgsProviderRegistry.instance().createProvider("ogr", gpkg_path,
                                                            options)
        return err is None

    @staticmethod
    def save_to_gpkg(layer: QgsVectorLayer, gpkg_path: str) -> tuple[
        bool, str]:
        """Exporte de manière persistante n'importe quelle couche (y compris virtuelle) dans un GeoPackage."""
        if not layer or not layer.isValid():
            return False, "Couche invalide ou absente."

        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = layer.name()
        options.actionOnExistingFile = (
            QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
            if os.path.exists(gpkg_path)
            else QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteFile
        )

        error, msg, _, _ = QgsVectorFileWriter.writeAsVectorFormatV3(
            layer,
            gpkg_path,
            QgsProject.instance().transformContext(),
            options
        )

        if error == QgsVectorFileWriter.WriterError.NoError:
            return True, ""
        else:
            return False, msg

    @staticmethod
    def add_computed_fields(layer: QgsVectorLayer, new_fields, compute_fn,
                            output_name=None) -> QgsVectorLayer | None:
        """Ajoute une série de champs calculés à une couche """
        if not layer or not layer.isValid():
            return None

        fs = layer.fields()
        out_fields = [QgsField(f.name(), f.type()) for f in fs] + new_fields

        temp = QgsVectorLayer("None",
                              layer.name() if output_name is None else output_name,
                              "memory")
        temp.dataProvider().addAttributes(out_fields)
        temp.updateFields()

        count = 0

        for feat in layer.getFeatures():
            computed_values = compute_fn(feat)

            new_feat = QgsFeature(temp.fields())
            new_feat.setAttributes(list(feat.attributes()) + computed_values)
            temp.dataProvider().addFeature(new_feat)
            count += 1

        if count == 0:
            return None

        return temp
