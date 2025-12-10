from osgeo import ogr, osr
import os

# ---------------------------
# INPUTS
# ---------------------------
polygons_path = r"C:\Users\usuario\Documents\GitHub\printed_maps_generalization\API extraction\output\osm_churches_buffer150.gpkg"

flickr_points_path = r"C:\Users\usuario\Documents\GitHub\printed_maps_generalization\API extraction\output\flickr_20251203_202352.geojson"
commons_points_path = r"C:\Users\usuario\Documents\GitHub\printed_maps_generalization\API extraction\output\commons_20251209_145837.geojson"

# ---------------------------
# OUTPUT
# ---------------------------
output_path = r"C:\Users\usuario\Documents\GitHub\printed_maps_generalization\API extraction\output\osm_churches_buffer150_with_counts.gpkg"


def main():
    ogr.UseExceptions()

    # ---- Open polygons ----
    print("Opening polygon dataset...")
    poly_ds = ogr.Open(polygons_path, 0)  # read-only
    if poly_ds is None:
        raise RuntimeError(f"Could not open polygon file: {polygons_path}")
    poly_lyr = poly_ds.GetLayer(0)

    poly_srs = poly_lyr.GetSpatialRef()
    print("Polygon layer SRS:", poly_srs.ExportToWkt() if poly_srs else "None")

    gpkg_drv = ogr.GetDriverByName("GPKG")
    if gpkg_drv is None:
        raise RuntimeError("GPKG driver not available (check your GDAL/OSGeo4W install).")

    # ======================================================================
    # 1) Create TEMP GPKG with point layers + spatial index (speed-up)
    # ======================================================================
    base_dir = os.path.dirname(output_path)
    temp_points_path = os.path.join(base_dir, "temp_points_for_counts.gpkg")

    if os.path.exists(temp_points_path):
        print("Removing old temporary points GPKG...")
        gpkg_drv.DeleteDataSource(temp_points_path)

    print(f"Creating temporary points GeoPackage:\n  {temp_points_path}")
    tmp_ds = gpkg_drv.CreateDataSource(temp_points_path)
    if tmp_ds is None:
        raise RuntimeError(f"Could not create temp GPKG: {temp_points_path}")

    # ---- Copy Flickr points into temp GPKG ----
    print("Copying Flickr points into temp GPKG...")
    flickr_src_ds = ogr.Open(flickr_points_path, 0)
    if flickr_src_ds is None:
        raise RuntimeError(f"Could not open Flickr points file: {flickr_points_path}")
    flickr_src_lyr = flickr_src_ds.GetLayer(0)

    flickr_tmp_lyr = tmp_ds.CopyLayer(
        flickr_src_lyr, "flickr", ["SPATIAL_INDEX=YES"]
    )
    if flickr_tmp_lyr is None:
        raise RuntimeError("Could not copy Flickr layer into temp GPKG.")

    # ---- Copy Commons points into temp GPKG ----
    print("Copying Wikimedia Commons points into temp GPKG...")
    commons_src_ds = ogr.Open(commons_points_path, 0)
    if commons_src_ds is None:
        raise RuntimeError(f"Could not open Commons points file: {commons_points_path}")
    commons_src_lyr = commons_src_ds.GetLayer(0)

    commons_tmp_lyr = tmp_ds.CopyLayer(
        commons_src_lyr, "commons", ["SPATIAL_INDEX=YES"]
    )
    if commons_tmp_lyr is None:
        raise RuntimeError("Could not copy Commons layer into temp GPKG.")

    # Close original point datasets; we now use the temp GPKG
    flickr_src_ds = None
    commons_src_ds = None
    tmp_ds = None

    # ---- Re-open temp GPKG for reading with indexes ----
    tmp_ds = ogr.Open(temp_points_path, 0)
    if tmp_ds is None:
        raise RuntimeError(f"Could not re-open temp points GPKG: {temp_points_path}")

    flickr_lyr = tmp_ds.GetLayerByName("flickr")
    commons_lyr = tmp_ds.GetLayerByName("commons")

    if flickr_lyr is None or commons_lyr is None:
        raise RuntimeError("Could not find 'flickr' or 'commons' layer in temp GPKG.")

    flickr_srs = flickr_lyr.GetSpatialRef()
    commons_srs = commons_lyr.GetSpatialRef()

    print("Flickr layer SRS:", flickr_srs.ExportToWkt() if flickr_srs else "None")
    print("Commons layer SRS:", commons_srs.ExportToWkt() if commons_srs else "None")

    # ---- Build coordinate transformations (polygon CRS -> points CRS) ----
    flickr_transform = None
    commons_transform = None

    if poly_srs and flickr_srs and not poly_srs.IsSame(flickr_srs):
        flickr_transform = osr.CoordinateTransformation(poly_srs, flickr_srs)
        print("Will transform polygons -> Flickr CRS for filtering.")

    if poly_srs and commons_srs and not poly_srs.IsSame(commons_srs):
        commons_transform = osr.CoordinateTransformation(poly_srs, commons_srs)
        print("Will transform polygons -> Commons CRS for filtering.")

    # ===========================================
    # 2) Create output polygons layer + 2 fields
    # ===========================================
    if os.path.exists(output_path):
        print("Removing existing output GPKG...")
        gpkg_drv.DeleteDataSource(output_path)

    print("Creating output GeoPackage...")
    out_ds = gpkg_drv.CreateDataSource(output_path)
    if out_ds is None:
        raise RuntimeError(f"Could not create output file: {output_path}")

    out_layer_name = poly_lyr.GetName()
    out_lyr = out_ds.CopyLayer(poly_lyr, out_layer_name)
    if out_lyr is None:
        raise RuntimeError("Could not copy polygon layer to output.")

    # Add count fields if they don't exist
    layer_defn = out_lyr.GetLayerDefn()
    flickr_field_name = "flickr_photos"
    commons_field_name = "wikimedia_commons"

    if layer_defn.GetFieldIndex(flickr_field_name) == -1:
        print(f"Adding '{flickr_field_name}' field...")
        fdef = ogr.FieldDefn(flickr_field_name, ogr.OFTInteger)
        if out_lyr.CreateField(fdef) != 0:
            raise RuntimeError(f"Could not create field '{flickr_field_name}'.")

    if layer_defn.GetFieldIndex(commons_field_name) == -1:
        print(f"Adding '{commons_field_name}' field...")
        cdef = ogr.FieldDefn(commons_field_name, ogr.OFTInteger)
        if out_lyr.CreateField(cdef) != 0:
            raise RuntimeError(f"Could not create field '{commons_field_name}'.")

    # Re-fetch definition + indices
    layer_defn = out_lyr.GetLayerDefn()
    flickr_idx = layer_defn.GetFieldIndex(flickr_field_name)
    commons_idx = layer_defn.GetFieldIndex(commons_field_name)

    # ===========================
    # 3) Count points per polygon
    # ===========================
    print("Counting points in each polygon...")
    out_lyr.ResetReading()
    feature_count = out_lyr.GetFeatureCount()

    flickr_lyr.ResetReading()
    commons_lyr.ResetReading()

    for i, feat in enumerate(out_lyr, start=1):
        geom = feat.GetGeometryRef()
        if geom is None:
            feat.SetField(flickr_idx, 0)
            feat.SetField(commons_idx, 0)
            out_lyr.SetFeature(feat)
            continue

        # --- transform polygon geometry into each points CRS if needed ---
        # Flickr
        if flickr_transform is not None:
            geom_flickr = geom.Clone()
            geom_flickr.Transform(flickr_transform)
        else:
            geom_flickr = geom

        # Commons
        if commons_transform is not None:
            geom_commons = geom.Clone()
            geom_commons.Transform(commons_transform)
        else:
            geom_commons = geom

        # Apply spatial filters (this uses spatial index in temp GPKG)
        flickr_lyr.SetSpatialFilter(geom_flickr)
        commons_lyr.SetSpatialFilter(geom_commons)

        flickr_count = flickr_lyr.GetFeatureCount()
        commons_count = commons_lyr.GetFeatureCount()

        feat.SetField(flickr_idx, int(flickr_count))
        feat.SetField(commons_idx, int(commons_count))
        out_lyr.SetFeature(feat)

        if i % 100 == 0:
            print(f"  Processed {i}/{feature_count} polygons...")

    # Clear filters
    flickr_lyr.SetSpatialFilter(None)
    commons_lyr.SetSpatialFilter(None)

    print("Done!")
    print(f"Output written to:\n  {output_path}")
    print(f"(Optional) You can delete the temporary file if you like:\n  {temp_points_path}")


if __name__ == "__main__":
    main()