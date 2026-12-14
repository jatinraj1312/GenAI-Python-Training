# project/
#    |-----> m1.py m2.py ... m100.py
#    |-----> Dir1/
#                |__ m111.py m112.py m113.py
#                |__ Sub1/
#                      |___ m120.py
# ...
# --------------- //To run this project - import all 120 files

# file: ab.py               file: p1.py
# -------------            -------------
# app = 'flask'             import ab               import project
# port = 3000                      |--->module              |-->module
#                           var = 120
#                           print(var)
#                           print(ab.app) # Vs print(app) ->Error
# ---------------------
# __main__.app | flask       __main__.var | 120
# -------------|----------    ---------------------
# __main__.port| 3000           ab.app   | flask
# -------------------------   ----------------------
# package - structure
# ----------------------

# step 1:  create a project Folder/Directory
# step 2:  collect all the .py files under project Folder/Directory
# step 3:  create a package initialization file __init__.py
# step 4:  copy all the external symbols to __init__.py file
#              from Dir1.Dir2.Dir3.filename import *
# step 5:  test your package -> import Folder/Directory
#                               Folder.member


import os

def generate_init(package_path):
    """
    Automatically generates __init__.py files for a package
    and all its sub-packages.
    """

    for root, dirs, files in os.walk(package_path):
        init_path = os.path.join(root, "__init__.py")

        # Collect all .py files except __init__.py
        module_files = [
            f for f in files
            if f.endswith(".py") and f != "__init__.py"
        ]

        lines = []

        # Add import lines for each module
        for mf in module_files:
            module_name = mf[:-3]  # remove .py extension
            lines.append(f"from .{module_name} import *\n")

        # Write __init__.py
        with open(init_path, "w") as init_file:
            init_file.writelines(lines)

        print(f"Generated: {init_path}")


# ----------------------------------------------------
# RUN THE PACKAGE BUILDER HERE
# ----------------------------------------------------
project_folder = "C:\\Users\\Admin\\Documents\\training\\project"
generate_init(project_folder)

print("Package build complete!")
