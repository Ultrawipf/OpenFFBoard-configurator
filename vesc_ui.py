from PyQt6.QtWidgets import QMainWindow
from PyQt6.QtWidgets import QDialog
from PyQt6.QtWidgets import QWidget
from PyQt6.QtWidgets import QMessageBox,QVBoxLayout,QCheckBox,QButtonGroup 
from PyQt6 import uic
from helper import res_path,classlistToIds
from PyQt6.QtCore import QTimer
import main
from base_ui import WidgetUI
import math
from base_ui import CommunicationHandler
import portconf_ui

class VescUI(WidgetUI,CommunicationHandler):
    prefix = None
    def __init__(self, main=None, unique=None):
        WidgetUI.__init__(self, main,'vesc.ui')
        CommunicationHandler.__init__(self)
        self.main = main #type: main.MainUi
        self.timer = QTimer(self)
        
        self.pushButton_apply.clicked.connect(self.apply)
        self.pushButton_manualRead.clicked.connect(self.manualEncPosRead)
        self.pushButton_eraseOffset.clicked.connect(self.eraseOffset)
        self.pushButton_refresh.clicked.connect(self.init_ui)
        self.timer.timeout.connect(self.updateTimer)
        self.prefix = unique
        self.canOptions = portconf_ui.CanOptionsDialog(0,"CAN",main)
        self.pushButton_cansettings.clicked.connect(self.canOptions.exec)

        #self.checkBox_useEncoder.stateChanged.connect(lambda val : self.sendValue("vesc","useencoder",(0 if val == 0 else 1),instance=self.prefix))
        self.register_callback("vesc","offbcanid",self.spinBox_OFFB_can_id.setValue,self.prefix,int)
        self.register_callback("vesc","vesccanid",self.spinBox_VESC_can_Id.setValue,self.prefix,int)
        self.register_callback("vesc","useencoder",self.updateEncoderUI,self.prefix,int)
        self.register_callback("vesc","offset",self.updateOffset,self.prefix,int)

        self.register_callback("vesc","errorflags",self.errorCb,self.prefix,int)
        self.register_callback("vesc","encrate",self.label_encoder_rate.setText,self.prefix,str)
        self.register_callback("vesc","voltage",lambda mv : self.label_voltage.setText(f"{mv/1000}V"),self.prefix,int)
        self.register_callback("vesc","pos",self.posCb,self.prefix,int)
        self.register_callback("vesc","vescstate",self.stateCb,self.prefix,int)
        self.register_callback("vesc","torque",self.torqueCb,self.prefix,int)
        
        self.init_ui()

    def vescstate(self,i):
        _result = self.tr("Invalid state")
        if i == 0 :
            _result = self.tr("No connection")
        elif i == 1 :
            _result = self.tr("vesc FW incompatible")
        elif i == 2 :
            _result = self.tr("Comm ok")
        elif i == 3 :
            _result = self.tr("vesc compatible")
        elif i == 4 :
            _result = self.tr("ready")
        elif i == 5 :
            _result = self.tr("error")
        
        return _result
        
    # Tab is currently shown
    def showEvent(self,event):
        self.init_ui()
        self.timer.start(500)

    # Tab is hidden
    def hideEvent(self,event):
        self.timer.stop()

    def updateEncoderUI(self, dat):
        self.checkBox_useEncoder.setChecked(dat)
        visible = dat==1
        self.label_6.setVisible(visible)
        self.label_encoder_rate.setVisible(visible)
        self.label_pos.setVisible(visible)
        self.label_7.setVisible(visible)
        self.horizontalSlider_pos.setVisible(visible)
        self.line.setVisible(visible)
        self.label_9.setVisible(visible)
        self.doubleSpinBox_encoderOffset.setVisible(visible)
        self.pushButton_eraseOffset.setVisible(visible)


    def init_ui(self):
        self.send_commands("vesc",["offbcanid", "vesccanid",  "useencoder", "offset"],self.prefix)
    
    def updateOffset(self, preset):
        self.doubleSpinBox_encoderOffset.setValue(preset / 10000)

    # def updateCanSpd(self,preset):
    #     self.comboBox_baud.setCurrentIndex(preset-3) # 3 is lowest preset!

    def stateCb(self,state):
        self.label_state.setText(self.vescstate(state))
        if (state == 0) and (self.label_errors.isEnabled()):
            self.label_errors.setEnabled(0)
            self.label_voltage.setEnabled(0)
            self.label_encoder_rate.setEnabled(0)
        elif (state != 0) and (not self.label_errors.isEnabled()):
            self.label_errors.setEnabled(1)
            self.label_voltage.setEnabled(1)
            self.label_encoder_rate.setEnabled(1)

    def torqueCb(self,v):
        vesc_torque = math.ceil(v / 100)
        self.label_torque.setText(str(vesc_torque)) # not divide by 10000 but by 100 to display it in %
        if vesc_torque >= 0:
            self.progressBar_torqueneg.setValue(0)
            self.progressBar_torquepos.setValue(vesc_torque)
        else:
            self.progressBar_torqueneg.setValue(-vesc_torque)
            self.progressBar_torquepos.setValue(0)

    def posCb(self,v):
        vesc_encoder_position = ( 360 * v ) / 1000000000
        self.label_pos.setText("{:.2f}".format(vesc_encoder_position))
        self.horizontalSlider_pos.setValue(int(round(vesc_encoder_position)))

    def errorCb(self,dat):
        txt = self.tr("Ok")
        if dat != 0:
            txt = self.tr("Error code ") + str(dat)
        self.label_errors.setText(txt)


    def updateTimer(self):
        self.send_commands("vesc",["vescstate","errorflags","voltage","pos","encrate","torque"],self.prefix)
 
    def apply(self):
        OpenFFBoardCANId = str(self.spinBox_OFFB_can_id.value())
        VESCCANId = str(self.spinBox_VESC_can_Id.value())
        self.send_value("vesc","offbcanid",OpenFFBoardCANId,instance=self.prefix)
        self.send_value("vesc","vesccanid",VESCCANId,instance=self.prefix)
        self.send_value("vesc","useencoder",(1 if self.checkBox_useEncoder.isChecked() else 0),instance=self.prefix)
        self.init_ui() # Update UI
    
    def manualEncPosRead(self):
        self.send_command("vesc","forceposread",instance=self.prefix)

    def eraseOffset(self):
        self.send_value("vesc","offset",0,instance=self.prefix)
        self.init_ui()
