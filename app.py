import os
import sys
import ctypes
from ctypes import wintypes
import time
import threading
from datetime import datetime
import psutil
from pathlib import Path
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                            QHBoxLayout, QPushButton, QListWidget, QLabel, 
                            QProgressBar, QFileDialog, QMessageBox, QGroupBox,
                            QCheckBox, QTextEdit)
from PyQt5.QtCore import Qt, QThread, pyqtSignal
import win32file
import win32con
import shutil

# Constants for file signatures
MP4_SIGNATURE = b'ftyp'
SIGNATURE_LENGTH = 4

class RecoveryWorker(QThread):
    progress = pyqtSignal(int, str)
    found_files = pyqtSignal(list)
    finished = pyqtSignal()
    error = pyqtSignal(str)
    log_message = pyqtSignal(str)

    def __init__(self, drive_path, scan_deleted=True):
        super().__init__()
        self.drive_path = drive_path
        self.scan_deleted = scan_deleted
        self.stop_flag = False

    def run(self):
        try:
            if self.scan_deleted:
                self.scan_for_deleted_mp4()
            else:
                self.scan_for_existing_mp4()
        except Exception as e:
            self.error.emit(str(e))
        finally:
            self.finished.emit()

    def scan_for_existing_mp4(self):
        """Scan for existing MP4 files (for comparison)"""
        found_files = []
        
        try:
            total_size = 0
            for root, dirs, files in os.walk(self.drive_path):
                total_size += sum(os.path.getsize(os.path.join(root, f)) for f in files 
                                if not os.path.islink(os.path.join(root, f)))
            
            scanned_size = 0
            
            for root, dirs, files in os.walk(self.drive_path):
                if self.stop_flag:
                    break
                    
                for file in files:
                    if self.stop_flag:
                        break
                        
                    file_path = os.path.join(root, file)
                    file_ext = os.path.splitext(file)[1].lower()
                    
                    if file_ext == '.mp4':
                        try:
                            file_size = os.path.getsize(file_path)
                            file_mtime = datetime.fromtimestamp(os.path.getmtime(file_path))
                            
                            found_files.append({
                                'path': file_path,
                                'size': file_size,
                                'modified': file_mtime,
                                'name': file,
                                'status': 'Existing'
                            })
                        except:
                            continue
                
                scanned_size += sum(os.path.getsize(os.path.join(root, f)) for f in files 
                                  if not os.path.islink(os.path.join(root, f)))
                progress = min(100, int((scanned_size / total_size) * 100)) if total_size > 0 else 0
                self.progress.emit(progress, f"Scanning: {root}")
                
        except Exception as e:
            self.error.emit(f"Scan error: {str(e)}")
        
        self.found_files.emit(found_files)

    def scan_for_deleted_mp4(self):
        """Scan for deleted MP4 files by searching for file signatures"""
        found_files = []
        
        try:
            # Get the drive letter from the path
            drive_letter = self.drive_path[0] + ':'
            physical_drive = fr"\\.\{drive_letter}"
            
            self.log_message.emit(f"Opening drive: {physical_drive}")
            
            # Try to open the physical drive (requires admin privileges)
            try:
                drive_handle = win32file.CreateFile(
                    physical_drive,
                    win32file.GENERIC_READ,
                    win32file.FILE_SHARE_READ | win32file.FILE_SHARE_WRITE,
                    None,
                    win32file.OPEN_EXISTING,
                    0,
                    None
                )
            except Exception as e:
                self.error.emit(f"Failed to open drive: {e}. Run as administrator?")
                return
                
            # Get drive size
            drive_size = psutil.disk_usage(drive_letter + '\\').total
            chunk_size = 1024 * 1024  # 1MB chunks
            position = 0
            file_count = 0
            
            self.log_message.emit(f"Drive size: {drive_size // (1024*1024)} MB")
            
            while position < drive_size and not self.stop_flag:
                try:
                    # Read a chunk of data
                    win32file.SetFilePointer(drive_handle, position, win32file.FILE_BEGIN)
                    hr, data = win32file.ReadFile(drive_handle, chunk_size)
                    
                    # Search for MP4 signature in this chunk
                    offset = 0
                    while offset < len(data) - SIGNATURE_LENGTH:
                        if data[offset:offset+SIGNATURE_LENGTH] == MP4_SIGNATURE:
                            # Found a potential MP4 file
                            file_count += 1
                            
                            # Try to determine file size (this is approximate)
                            file_size = self.estimate_mp4_size(data[offset:offset+chunk_size])
                            
                            # Create a file info entry
                            file_info = {
                                'path': f"Deleted_MP4_{file_count}.mp4",
                                'size': file_size,
                                'modified': datetime.now(),
                                'name': f"Deleted_MP4_{file_count}.mp4",
                                'status': 'Deleted',
                                'position': position + offset,
                                'drive': drive_letter
                            }
                            
                            found_files.append(file_info)
                            self.log_message.emit(f"Found potential MP4 file at position {position + offset}")
                            
                            # Skip ahead to avoid finding the same file multiple times
                            offset += max(file_size, chunk_size // 10)
                        else:
                            offset += 1
                    
                    # Update progress
                    progress = min(100, int((position / drive_size) * 100))
                    self.progress.emit(progress, f"Scanning position: {position // (1024*1024)} MB")
                    
                    position += chunk_size
                    
                except Exception as e:
                    self.log_message.emit(f"Error reading at position {position}: {e}")
                    position += chunk_size
                    
            win32file.CloseHandle(drive_handle)
            
        except Exception as e:
            self.error.emit(f"Scan error: {str(e)}")
        
        self.found_files.emit(found_files)

    def estimate_mp4_size(self, data):
        """Very rough estimation of MP4 file size by looking for moov box"""
        # This is a simplified approach - real recovery would need more sophisticated parsing
        moov_pos = data.find(b'moov')
        if moov_pos > 0:
            # Read the size from the moov box header
            try:
                size_bytes = data[moov_pos-4:moov_pos]
                size = int.from_bytes(size_bytes, byteorder='big')
                return max(size, 1024 * 1024)  # At least 1MB
            except:
                pass
        
        # Default size if we can't determine
        return 10 * 1024 * 1024  # 10MB

    def stop(self):
        self.stop_flag = True

class VideoRestoreApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Deleted MP4 Video Recovery Tool")
        self.setGeometry(100, 100, 1000, 700)
        
        self.recovery_worker = None
        self.found_files = []
        self.init_ui()
        
    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        
        layout = QVBoxLayout(central_widget)
        
        # Title
        title = QLabel("Deleted MP4 Video Recovery Tool")
        title.setStyleSheet("font-size: 16pt; font-weight: bold; margin: 10px;")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        
        # Description
        desc = QLabel("This tool helps you recover deleted MP4 videos from your computer by scanning for file signatures")
        desc.setWordWrap(True)
        desc.setAlignment(Qt.AlignCenter)
        layout.addWidget(desc)
        
        # Drive selection
        drive_layout = QHBoxLayout()
        drive_layout.addWidget(QLabel("Select Drive to Scan:"))
        
        self.drive_combo = QListWidget()
        self.drive_combo.setMaximumHeight(100)
        self.populate_drives()
        drive_layout.addWidget(self.drive_combo)
        
        layout.addLayout(drive_layout)
        
        # Scan options
        options_group = QGroupBox("Scan Options")
        options_layout = QVBoxLayout()
        
        self.deep_scan_cb = QCheckBox("Deep Scan (slower but more thorough)")
        options_layout.addWidget(self.deep_scan_cb)
        
        self.quick_scan_cb = QCheckBox("Quick Scan (faster but might miss some files)")
        self.quick_scan_cb.setChecked(True)
        options_layout.addWidget(self.quick_scan_cb)
        
        options_group.setLayout(options_layout)
        layout.addWidget(options_group)
        
        # Buttons
        button_layout = QHBoxLayout()
        
        self.scan_btn = QPushButton("Scan for Deleted MP4 Videos")
        self.scan_btn.clicked.connect(self.start_scan)
        button_layout.addWidget(self.scan_btn)
        
        self.stop_btn = QPushButton("Stop Scan")
        self.stop_btn.clicked.connect(self.stop_scan)
        self.stop_btn.setEnabled(False)
        button_layout.addWidget(self.stop_btn)
        
        self.recover_btn = QPushButton("Recover Selected")
        self.recover_btn.clicked.connect(self.recover_files)
        self.recover_btn.setEnabled(False)
        button_layout.addWidget(self.recover_btn)
        
        layout.addLayout(button_layout)
        
        # Progress bar
        self.progress_bar = QProgressBar()
        layout.addWidget(self.progress_bar)
        
        # Status label
        self.status_label = QLabel("Ready to scan for deleted MP4 videos")
        layout.addWidget(self.status_label)
        
        # Results list
        self.results_list = QListWidget()
        self.results_list.setSelectionMode(QListWidget.MultiSelection)
        layout.addWidget(QLabel("Found MP4 Videos:"))
        layout.addWidget(self.results_list)
        
        # Log area
        layout.addWidget(QLabel("Scan Log:"))
        self.log_area = QTextEdit()
        self.log_area.setMaximumHeight(150)
        self.log_area.setReadOnly(True)
        layout.addWidget(self.log_area)

    def populate_drives(self):
        drives = []
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for letter in range(65, 91):
            if bitmask & 1:
                drive = chr(letter) + ":\\"
                if os.path.exists(drive):
                    drives.append(drive)
            bitmask >>= 1
        
        self.drive_combo.addItems(drives)

    def start_scan(self):
        selected_items = self.drive_combo.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "Warning", "Please select a drive to scan")
            return
        
        drive_path = selected_items[0].text()
        deep_scan = self.deep_scan_cb.isChecked()
        
        self.status_label.setText(f"Scanning for deleted MP4 videos on {drive_path}...")
        self.log_area.append(f"Starting scan on {drive_path}...")
        
        self.scan_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.progress_bar.setValue(0)
        
        self.recovery_worker = RecoveryWorker(drive_path, scan_deleted=True)
        self.recovery_worker.progress.connect(self.update_progress)
        self.recovery_worker.found_files.connect(self.display_results)
        self.recovery_worker.finished.connect(self.scan_finished)
        self.recovery_worker.error.connect(self.show_error)
        self.recovery_worker.log_message.connect(self.log_message)
        self.recovery_worker.start()

    def stop_scan(self):
        if self.recovery_worker:
            self.recovery_worker.stop()
            self.recovery_worker.wait()
        self.scan_finished()

    def update_progress(self, value, message):
        self.progress_bar.setValue(value)
        self.status_label.setText(message)

    def display_results(self, files):
        self.found_files = files
        self.results_list.clear()
        for file_info in files:
            size_mb = file_info['size'] / (1024 * 1024)
            item_text = f"{file_info['name']} - {size_mb:.2f}MB - {file_info['status']}"
            self.results_list.addItem(item_text)
        
        if files:
            self.recover_btn.setEnabled(True)
            self.status_label.setText(f"Found {len(files)} MP4 videos ({sum(1 for f in files if f['status'] == 'Deleted')} deleted)")
        else:
            self.status_label.setText("No MP4 videos found")

    def scan_finished(self):
        self.scan_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.status_label.setText("Scan completed")

    def show_error(self, error_msg):
        QMessageBox.critical(self, "Error", error_msg)
        self.log_area.append(f"ERROR: {error_msg}")
        self.scan_finished()

    def log_message(self, message):
        self.log_area.append(message)

    def recover_files(self):
        selected_indices = self.results_list.selectedIndexes()
        if not selected_indices:
            QMessageBox.warning(self, "Warning", "Please select MP4 videos to recover")
            return
        
        save_dir = QFileDialog.getExistingDirectory(self, "Select Recovery Directory")
        if not save_dir:
            return
        
        recovered_count = 0
        for index in selected_indices:
            file_info = self.found_files[index.row()]
            
            try:
                # Create recovery directory if it doesn't exist
                recovery_dir = os.path.join(save_dir, "Recovered_MP4_Videos")
                os.makedirs(recovery_dir, exist_ok=True)
                
                if file_info['status'] == 'Existing':
                    # Just copy existing file
                    recovery_path = os.path.join(recovery_dir, file_info['name'])
                    shutil.copy2(file_info['path'], recovery_path)
                    recovered_count += 1
                    self.log_area.append(f"Copied existing file: {file_info['name']}")
                else:
                    # Try to recover deleted file
                    recovery_path = os.path.join(recovery_dir, file_info['name'])
                    if self.recover_deleted_file(file_info, recovery_path):
                        recovered_count += 1
                        self.log_area.append(f"Recovered deleted file: {file_info['name']}")
                    else:
                        self.log_area.append(f"Failed to recover: {file_info['name']}")
                
            except Exception as e:
                self.log_area.append(f"Error recovering {file_info['name']}: {str(e)}")
        
        QMessageBox.information(self, "Success", f"Recovered {recovered_count} MP4 video(s) to {save_dir}")

    def recover_deleted_file(self, file_info, recovery_path):
        """Attempt to recover a deleted file from disk"""
        try:
            drive_letter = file_info['drive']
            position = file_info['position']
            size = file_info['size']
            
            physical_drive = fr"\\.\{drive_letter}"
            
            # Open the drive
            drive_handle = win32file.CreateFile(
                physical_drive,
                win32file.GENERIC_READ,
                win32file.FILE_SHARE_READ | win32file.FILE_SHARE_WRITE,
                None,
                win32file.OPEN_EXISTING,
                0,
                None
            )
            
            # Position the file pointer
            win32file.SetFilePointer(drive_handle, position, win32file.FILE_BEGIN)
            
            # Read the data
            hr, data = win32file.ReadFile(drive_handle, size)
            
            # Write to recovery file
            with open(recovery_path, 'wb') as f:
                f.write(data)
            
            win32file.CloseHandle(drive_handle)
            return True
            
        except Exception as e:
            self.log_area.append(f"Recovery error: {str(e)}")
            return False

def main():
    app = QApplication(sys.argv)
    window = VideoRestoreApp()
    window.show()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()