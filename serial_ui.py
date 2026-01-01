"""Serial UI module.

Regroup all required classes to manage the Serial Connection UI
and the link with the communication module.

Module : serial_ui
Authors : yannick
"""
from concurrent.futures import process
import PyQt6.QtGui
import PyQt6.QtSerialPort
import PyQt6.QtCore
import PyQt6.QtWidgets
import base_ui
import main
import updater


class SerialChooser(base_ui.WidgetUI, base_ui.CommunicationHandler):
    """This classe is the main Serial Chooser manager.

    *) Display the UI
    *) Manage the user interraction : connect/disconnect
    *) Manage the serial port status
    """

    OFFICIAL_VID_PID = [(0x1209, 0xFFB0)]  # Highlighted in serial selector
    connected = PyQt6.QtCore.pyqtSignal(bool)
    shown = PyQt6.QtCore.pyqtSignal()
    hidden = PyQt6.QtCore.pyqtSignal()
    visible = PyQt6.QtCore.pyqtSignal(bool)

    def __init__(self, serial: PyQt6.QtSerialPort.QSerialPort, main_ui: main.MainUi):
        """Initialize the manager with the QSerialPort for serial commmunication and the mainUi."""
        base_ui.WidgetUI.__init__(self, main_ui, "serialchooser.ui")
        base_ui.CommunicationHandler.__init__(self)
        self._serial = serial
        self.main = main_ui
        self._port = None
        self._ports = []
        self._logging = False
        self._closing = False

        self._serial.errorOccurred.connect(self.serial_error)

        self.pushButton_refresh.clicked.connect(self.get_ports)
        self.pushButton_connect.clicked.connect(self.serial_connect_button)
        self.pushButton_update.clicked.connect(self.open_settings_firmware_tab)
        
        self.update()
        # Initially hide the update button (already hidden in UI file)
        self.pushButton_update.setVisible(False)

    def showEvent(self, event): # pylint: disable=unused-argument, invalid-name
        """On show event, init the param.

        Connect the communication module with the history widget to load the board response.
        """
        self.shown.emit()

    # Tab is hidden
    def hideEvent(self, event): # pylint: disable=unused-argument, invalid-name
        """On hide event, disconnect the event.

        Disconnect the communication module with the history widget
        to stop to log the board response.
        """
        self.hidden.emit()

    def update(self):
        """Update the UI when a connection is successfull.

        Disable connection button, dropbox, etc.
        Emit for all the UI the [connected] event.
        """
        if self._serial.isOpen():
            self.pushButton_connect.setText(self.tr("Disconnect"))
            self.pushButton_refresh.setVisible(False)
            self.comboBox_port.setVisible(False)
            self.label_port.setVisible(True)
            self.label_port.setText(self.comboBox_port.currentText())
            self.connected.emit(True)
        else:
            self.pushButton_connect.setText(self.tr("Connect"))
            self.pushButton_refresh.setVisible(True)
            self.comboBox_port.setVisible(True)
            self.label_port.setVisible(False)
            self.connected.emit(False)

    def serial_connect_button(self):
        """Check if it's not connected, and call start the serial connection."""
        if not self._serial.isOpen() and self._port is not None:
            self.serial_connect()
        else:
            self._serial.close()

        self.update()

    def serial_connect(self):
        """Check if port is not open and open it with right settings."""
        self.select_port(self.comboBox_port.currentIndex())

        if not self._serial.isOpen() and self._port is not None:
            self.main.log("Connecting...")
            self._serial.setPort(self._port)
            self._serial.setBaudRate(115200)
            self._serial.open(PyQt6.QtCore.QIODevice.OpenModeFlag.ReadWrite)
            if not self._serial.isOpen():
                self.main.log("Can not open port")
            else:
                # Discard whatever the OS buffered before we started listening
                self._serial.clear(PyQt6.QtSerialPort.QSerialPort.Direction.AllDirections)
                self._serial.setDataTerminalReady(True)

    def serial_error(self, error):
        """Close the port when the device reports an unrecoverable error."""
        errors = PyQt6.QtSerialPort.QSerialPort.SerialPortError
        if error in (errors.NoError, errors.NotOpenError) or self._closing:
            return

        self.main.log("Serial error: " + self._serial.errorString())
        if error in (errors.ResourceError, errors.DeviceNotFoundError, errors.PermissionError) and self._serial.isOpen():
            self._closing = True
            self.main.reset_port(immediate=True)
            self._closing = False

    def select_port(self, port_id):
        """Change the selected port."""
        if port_id != -1 and len(self._ports) != 0:
            self._port = self._ports[port_id]
        else:
            self._port = None

    def get_ports(self):
        """Get all the serial port available on the computer.

        If the VID.VIP is compatible with openFFBoard color the text in green,
        else put it in red.
        """
        oldport = self._port if self._port else None

        self._ports = PyQt6.QtSerialPort.QSerialPortInfo().availablePorts()
        self.comboBox_port.clear()
        sel_idx = 0
        nb_compatible_device = 0
        for i, port in enumerate(self._ports):
            supported_vid_pid = (
                port.vendorIdentifier(),
                port.productIdentifier(),
            ) in self.OFFICIAL_VID_PID
  	    

            if supported_vid_pid and not port.portName().startswith("cu."):
                name = F"FFBoard device ({port.portName()})"
            else:
                name = F"{port.description()} ({port.portName()})"
                
            self.comboBox_port.addItem(name)

            if supported_vid_pid and not name.startswith("cu."):
                sel_idx = i
                nb_compatible_device = nb_compatible_device + 1
                self.comboBox_port.setItemData(
                    i,
                    PyQt6.QtGui.QColor(0x00FF00),
                    PyQt6.QtCore.Qt.ItemDataRole.ForegroundRole,
                )
            else:
                self.comboBox_port.setItemData(
                    i,
                    PyQt6.QtGui.QColor(0x990000),
                    PyQt6.QtCore.Qt.ItemDataRole.ForegroundRole,
                )

        plist = [p.portName() for p in self._ports]
        if (
            (oldport is not None)
            and (
                (oldport.vendorIdentifier(), oldport.productIdentifier())
                in self.OFFICIAL_VID_PID
            )
            and (oldport.portName() in plist)
        ):
            self.comboBox_port.setCurrentIndex(plist.index(oldport.portName()))
        else:
            self.comboBox_port.setCurrentIndex(sel_idx)  # preselect found entry

        self.select_port(self.comboBox_port.currentIndex())
        self.update()

        return nb_compatible_device
    
    def auto_connect(self, nb_compatible_device):
        if (nb_compatible_device == 1) :
            self.serial_connect_button()

    def update_port_name_outdated(self):
        """Change the color of the port name in the combo box."""
        # Get the current text of the combo box
        current_text = self.label_port.text() #self.comboBox_port.currentText()
        outdated_text = " [OUTDATED !]"
        self.label_port.setEnabled(False)
        
        # If we have a valid text, change its color
        if current_text and not (outdated_text in current_text) :
            #current_index = self.comboBox_port.currentIndex()
            #self.comboBox_port.setItemText(current_index, current_text + outdated_text)
            self.label_port.setText(current_text + outdated_text) 
    
    def check_for_updates(self):
        """Check for available updates and show/hide the update button accordingly."""
        # Check firmware version against latest release
        release = updater.GithubRelease.get_latest_release(updater.MAINREPO)
        if not release:
            return
        releaseversion, _ = updater.GithubRelease.get_version(release)
        # Compare firmware version with latest release
        if updater.UpdateChecker.compare_versions(self.main.fw_version_str, releaseversion):
            # New release available for firmware
            self.pushButton_update.setText(f"Update available {releaseversion}")
            self.pushButton_update.setVisible(True)
        else:
            self.pushButton_update.setVisible(False)
    
    def open_settings_firmware_tab(self):
        """Open the settings tab and select the firmware sub-tab when update button is clicked."""
        self.main.select_tab("settings")
        try:
            # Use a single shot timer to delay the tab selection
            PyQt6.QtCore.QTimer.singleShot(100, self.select_update_tab)
        except Exception as e:
            pass

    def select_update_tab(self):
        """Select the Update Browser tab in the settings UI."""
        try:
            # Try to access the tabWidget_update and select the second tab (index 1)
            self.main.settings_ui.findChild(PyQt6.QtWidgets.QTabWidget).setCurrentIndex(1)
        except Exception as e:
            pass
